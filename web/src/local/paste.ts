// 사이트에서 복사한 글자를 댓글별(글 하나) 또는 게시글별(게시글 목록)로 나눈다. 사이트에 접속하지 않고 받은 글자만 본다.

export type SplitMode = 'auto' | 'time-first' | 'time-last' | 'blank' | 'line'

/** post: 게시글 목록의 글, comment: 글 하나의 댓글 */
export type PasteKind = 'post' | 'comment'

export interface PastedComment {
  id: string
  body: string
  author: string | null
  postedAt: string | null
}

const MAX_BODY = 10_000
const ABSOLUTE =
  /^(?:(\d{4}|\d{2})[-./]\s?)?(\d{1,2})[-./]\s?(\d{1,2})\.?(?:\s*\([일월화수목금토]\))?(?:\s*(오전|오후)?\s*(\d{1,2}):(\d{2})(?::\d{2})?)?$/
const RELATIVE = /^(\d+)\s*(초|분|시간|일|주|개월|달|년)\s*전$/
const SUFFIX = /\s*(?:\((?:수정됨|편집됨)\)|수정됨|삭제|신고|답글(?:쓰기)?)\s*$/
const INLINE_HEAD = /^(.{1,40}?)(?:\t+| {2,}|\s*[|·]\s*)(\S.*)$/
const UNIT_MS: Record<string, number> = { 초: 1e3, 분: 6e4, 시간: 36e5, 일: 864e5 }

// 댓글마다 붙는 버튼·숫자. 시간 표시로 나눌 때만 걸러낸다.
// '좋아요', '추천'만 있는 줄은 진짜 댓글일 수 있어 숫자가 붙은 것만 거른다
const NOISE = new RegExp(
  '^(?:' +
    [
      '답글(?:쓰기|\\s*\\d*\\s*개?)?', '답글\\s*(?:숨기기|더보기)', '신고', '수정', '삭제', '공유',
      '추천\\s*\\d+', '비추천\\s*\\d+', '공감\\s*\\d+', '비공감\\s*\\d+', '공감/비공감', '좋아요\\s*\\d+', '싫어요\\s*\\d+',
      '더보기', '자세히\\s*(?:보기|알아보기)', '간략히(?:\\s*보기)?', '댓글모음', '옵션\\s*열기', '정렬\\s*기준', '댓글 추가\\.*',
      '댓글\\s*[\\d,]+\\s*개', '.{1,60}님이 고정함', '\\d[\\d,]*(?:\\.\\d+)?\\s*[천만]?',
    ].join('|') +
    ')$',
)
// 글 없이 이모티콘만 단 댓글은 닉네임 한 줄만 남는다
const AUTHOR_ONLY = /\(\d{1,3}\.\d{1,3}\)$|\*{3,}$|^@\S+$/

interface Time { postedAt: string | null; exact: boolean }

/** 줄 전체가 작성 시각이면 해석한다. 'n주 전'처럼 날짜가 부정확하면 postedAt 은 비운다. */
export function parseTime(line: string, now: Date): Time | null {
  let v = line.trim()
  for (let next = v.replace(SUFFIX, ''); next !== v; next = v.replace(SUFFIX, '')) v = next
  if (v === '방금 전' || v === '방금') return { postedAt: now.toISOString(), exact: false }
  const r = RELATIVE.exec(v)
  if (r) {
    const unit = UNIT_MS[r[2]]
    return { postedAt: unit ? new Date(now.getTime() - Number(r[1]) * unit).toISOString() : null, exact: false }
  }
  const m = ABSOLUTE.exec(v)
  // '3.5' 같은 숫자와 헷갈리지 않게 연도나 시각 중 하나는 있어야 한다
  if (!m || (!m[1] && !m[5])) return null
  const [month, day] = [Number(m[2]), Number(m[3])]
  let hour = Number(m[5] ?? 0)
  if (m[4] === '오후' && hour < 12) hour += 12
  if (m[4] === '오전' && hour === 12) hour = 0
  if (month < 1 || month > 12 || day < 1 || day > 31 || hour > 23 || Number(m[6] ?? 0) > 59) return null
  const at = (year: number) => {
    const p = (n: number) => String(n).padStart(2, '0')
    return new Date(`${year}-${p(month)}-${p(day)}T${p(hour)}:${m[6] ?? '00'}:00+09:00`) // 한국 시간
  }
  let date: Date
  if (m[1]) date = at(m[1].length === 2 ? 2000 + Number(m[1]) : Number(m[1]))
  else {
    date = at(now.getFullYear())
    if (date.getTime() > now.getTime() + 864e5) date = at(now.getFullYear() - 1)
  }
  return Number.isNaN(date.getTime()) ? null : { postedAt: date.toISOString(), exact: true }
}

/** 중복 확인용 짧은 값 (cyrb53). 보안 용도가 아니다. */
function hash(text: string): string {
  let a = 0xdeadbeef
  let b = 0x41c6ce57
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i)
    a = Math.imul(a ^ c, 2654435761)
    b = Math.imul(b ^ c, 1597334677)
  }
  a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909)
  b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909)
  return 'p' + (4294967296 * (2097151 & b) + (a >>> 0)).toString(36)
}

const BOARD_TIME = /^(\d{1,2}):(\d{2})(?::\d{2})?$/
const BOARD_DAY = /^(\d{1,2})[-./](\d{1,2})$/

/** 게시글 목록의 작성일. 댓글과 달리 '09:30'(오늘)이나 '12.19'만 적는 곳이 많다. */
function parseBoardTime(token: string, now: Date, clock: boolean): Time | null {
  const full = parseTime(token, now)
  if (full) return full
  const kst = new Date(now.getTime() + 9 * 36e5).toISOString().slice(0, 10)
  if (clock && BOARD_TIME.test(token)) {
    const t = parseTime(`${kst} ${token}`, now)
    if (!t?.postedAt || Date.parse(t.postedAt) <= now.getTime() + 3e5) return t
    return { ...t, postedAt: new Date(Date.parse(t.postedAt) - 864e5).toISOString() }
  }
  return BOARD_DAY.test(token) ? parseTime(`${token} 00:00`, now) : null
}

const POST_NOISE =
  /^(?:번호|말머리|제목|글쓴이|작성자|작성일|등록일|날짜|조회수?|추천수?|구분|분류|[•·|/-]|[[(]\d+(?:\/\d+)?[\])]|(?:조회수?|추천수?|댓글수?)\s*[\d,.]+\s*[천만억]?\s*[회개]?|지금 재생 중|\d[\d,]*(?:\.\d+)?\s*[천만]?)$/
const NOTICE = /^(?:전체\s*)?(?:공지|설문|필독|광고|AD)$/i
const REPLY_COUNT = /\s*(?:\[\d+(?:\/\d+)?\]|\(\d{1,3}\))$/
const DURATION = /^\d{1,2}(?::\d{2}){1,2}$/

/**
 * 게시글 목록을 글별로 나눈다. 글마다 작성일이 하나씩 있다고 보고, 앞 글의 작성일과 이 글의 작성일
 * 사이에 있는 제목과 작성자를 찾는다. 번호·조회수·추천수·공지·광고는 뺀다.
 */
export function splitPosts(
  text: string,
  mode: SplitMode = 'auto',
  { now = new Date(), youtube = false } = {},
): PastedComment[] {
  const out: (PastedComment | null)[] = []
  const post = (title: string, author: string | null, time: Time | null) => {
    // 목록의 날짜 표기는 '09:30' → '12.20' 처럼 바뀌므로 구분에는 제목과 작성자만 쓴다
    const c = make([title.replace(REPLY_COUNT, '')], author, time && { ...time, exact: false })
    out.push(c)
  }
  const lines = clean(text)
  if (mode === 'auto') {
    let row: string[] = []
    let tabs = false
    for (const line of lines) {
      for (const cell of line.split('\t')) {
        const parts = cell.split(/\s[|·•/]\s/).map((s) => s.trim())
        const tokens = parts.some((p) => parseBoardTime(p, now, !youtube)) ? parts : [cell.trim()]
        for (const token of tokens) {
          if (!token || (youtube && DURATION.test(token))) continue
          const time = parseBoardTime(token, now, !youtube)
          if (!time) {
            if (!POST_NOISE.test(token)) row.push(token)
            continue
          }
          if (row.length && !row.some((t) => NOTICE.test(t))) {
            const author = row.length > 1 ? row.pop()! : null
            // 표는 '말머리, 제목' 순서라 마지막 칸이, 그 밖에는 짧은 말머리를 뺀 첫 줄이 제목이다
            const title = tabs ? row.at(-1)! : row.length > 1 && row[0].length <= 6 ? row[1] : row[0]
            post(title, author, time)
          }
          row = []
          tabs = false
        }
        if (line.includes('\t')) tabs = true
      }
    }
  }
  if (!out.length) for (const line of lines) if (!POST_NOISE.test(line.trim())) post(line.trim(), null, null)
  return unique(out)
}

/** 복사한 글에 들어 있는 링크: 제목 → 주소. 글마다 원래 주소를 붙이는 데 쓴다. */
export function pastedLinks(html: string): Map<string, string> {
  const links = new Map<string, string>()
  for (const a of new DOMParser().parseFromString(html, 'text/html').querySelectorAll('a[href]')) {
    const title = ((a.querySelector('strong, h2, h3, h4') ?? a).textContent ?? '')
      .replace(/\s+/g, ' ')
      .trim()
      .replace(REPLY_COUNT, '')
    const url = cleanUrl(a.getAttribute('href')!)
    if (title && url && !links.has(title)) links.set(title, url)
  }
  return links
}

const clean = (text: string) => text.replace(/\r\n?/g, '\n').replace(/[\u00a0\u200b\ufeff]/g, ' ').split('\n')

/** 페이지를 겹쳐 복사해도 같은 글은 한 번만 본다 */
const unique = (found: (PastedComment | null)[]) => [
  ...new Map(found.flatMap((c) => (c ? [[c.id, c] as const] : []))).values(),
]

function make(lines: string[], author: string | null, time: Time | null): PastedComment | null {
  const body = lines.join('\n').trim().slice(0, MAX_BODY)
  if (!body) return null
  // '3일 전'은 붙여넣을 때마다 달라지므로 정확한 시각일 때만 구분에 쓴다
  const id = hash([author ?? '', time?.exact ? time.postedAt : '', body.replace(/\s+/g, ' ')].join('\n'))
  return { id, body, author: author?.slice(0, 200) || null, postedAt: time?.postedAt ?? null }
}

interface Mark extends Time { author: string | null }
type Line = string | Mark

function byTime(lines: Line[], mode: SplitMode): PastedComment[] {
  const marks = lines.flatMap((l, i) => (typeof l === 'string' ? [] : [i]))
  const textAfterLast = lines.length - 1 - marks.at(-1)!
  const handles = marks.filter((i) => typeof lines[i - 1] === 'string' && (lines[i - 1] as string).startsWith('@'))
  // 마지막 시간 뒤에 글이 있으면 '시간 → 본문', 없으면 '본문 → 시간' 순서로 본다
  const timeFirst =
    mode === 'time-first' || (mode === 'auto' && (textAfterLast > 0 || handles.length * 2 >= marks.length))
  const out: (PastedComment | null)[] = []
  marks.forEach((at, k) => {
    const mark = lines[at] as Mark
    if (timeFirst) {
      const prev = k === 0 ? [] : lines.slice(marks[k - 1] + 1, at)
      const before = (k === 0 ? lines.slice(0, at) : prev) as string[]
      const next = marks[k + 1]
      const body = lines.slice(at + 1, next ?? lines.length) as string[]
      // 다음 댓글의 닉네임이 본문 끝에 붙어 있다 (시간과 같은 줄에 있으면 빼지 않는다)
      if (next !== undefined && !(lines[next] as Mark).author) body.pop()
      out.push(make(body, mark.author ?? before.at(-1) ?? null, mark))
    } else {
      const block = lines.slice(k === 0 ? 0 : marks[k - 1] + 1, at) as string[]
      if (mark.author) out.push(make(block, mark.author, mark))
      else if (block.length > 1) out.push(make(block.slice(1), block[0], mark))
      else if (block.length === 1 && !AUTHOR_ONLY.test(block[0])) out.push(make(block, null, mark))
    }
  })
  return out.filter((c) => c !== null)
}

// 전체 선택(⌘A)으로 복사한 페이지에서 댓글을 찾는 단서
const ACTION =
  /^(?:답글(?:쓰기|\s*달기)?(?:\s*\d+\s*개?)?|(?:비?공감|비?추천|좋아요|싫어요)\s*\d+|공감\/비공감|(?:댓글\s*)?(?:찬성|반대|비?추천)하기(?:\s*\d+)?|신고(?:하기)?)$/
const SORT =
  /^(?:(?:순?공감순|최신순|공감비율순|답글순|과거순|추천순|찬반순|등록순|작성순|오래된순)\s*)+$/
const HEADER =
  /^(?:(?:전체\s*)?댓글\s*[\d,]+\s*개?|MY\s*댓글|.{0,20}댓글 (?:정책|운영).{0,20}|클린봇.{0,40}|.{0,20}정렬.{0,10}|등록|댓글 (?:입력|쓰기|작성).{0,10})$/
const ARTICLE_HEAD = /^(?:기사)?\s*(?:입력|수정|승인|등록)\s*\d/
const REMOVED = /^(?:.{0,15}삭제된 댓글입니다\.?|클린봇이 .{0,30}댓글입니다\.?|.{0,20}(?:숨김|가려진|블라인드).{0,10}댓글입니다\.?)$/

/**
 * 페이지 전체를 복사한 글에서 댓글만 고른다. 작성 시각 근처에 답글·공감 같은 버튼이 있어야 댓글로 본다
 * (기사 입력 시각이나 관련 기사의 '3시간 전'은 버튼이 없어 걸러진다).
 *   네이버 모양: 작성자 → 본문 → 시각 → 버튼 / 다음 모양: 작성자 → 시각 → 본문 → 버튼
 */
function commentsInPage(raw: string[], now: Date): PastedComment[] {
  const out: (PastedComment | null)[] = []
  let block: string[] = [] // 앞 버튼(또는 댓글 머리) 뒤로 나온 글
  let open: { author: string | null; time: Time; body: string[] } | null = null
  let last: Time | null = null // 바로 앞이 작성 시각이면 그 시각
  const add = (author: string | null, body: string[], time: Time) => {
    if (!REMOVED.test(body.join(' ')) && !ARTICLE_HEAD.test(author ?? '')) out.push(make(body, author, time))
  }
  for (const r of raw) {
    const line = r.trim()
    if (!line) continue
    const time = parseTime(line, now)
    if (ACTION.test(line)) {
      if (last && block.length) {
        // 첫 댓글 앞에는 메뉴와 기사가 붙어 있을 수 있다. 가려진 아이디(abcd****)가 있으면 거기부터 본다
        const id = block.slice(0, -1).findLastIndex((l) => /\S\*{2,}$/.test(l))
        const own = !out.length && id > 0 ? block.slice(id) : block.length > 8 && !out.length ? block.slice(-2) : block
        if (own.length > 1) add(own[0], own.slice(1), last)
        else if (!AUTHOR_ONLY.test(own[0])) add(null, own, last)
      } else if (open?.body.length) add(open.author, open.body, open.time)
      block = []
      open = last = null
    } else if (time) {
      open = { author: block.at(-1) ?? null, time, body: [] }
      last = time
    } else if (SORT.test(line) || HEADER.test(line)) {
      block = []
      open = last = null
    } else if (!NOISE.test(line)) {
      if (last) block = [] // 시각 바로 뒤에 글이 오면 '시각 → 본문' 모양이다
      last = null
      block.push(line)
      open?.body.push(line)
    }
  }
  return unique(out)
}

/** 전체 복사로 분석하는 사이트. 프로그램 접속을 막아 두어 링크로는 읽지 않는다. */
export function needsPaste(value: string): boolean {
  const url = cleanUrl(value)
  return !!url && pageKind(url) !== null && /(^|\.)(naver\.com|daum\.net|fmkorea\.com)$/.test(new URL(url).hostname)
}

/** 링크를 넣지 않았을 때, 복사한 내용 안의 링크를 보고 어느 사이트인지 짐작한다. */
export function pastedSite(html: string): 'page' | 'youtube' | null {
  const count = { page: 0, youtube: 0, other: 0 }
  for (const a of new DOMParser().parseFromString(html, 'text/html').querySelectorAll('a[href]')) {
    const url = cleanUrl(a.getAttribute('href')!)
    if (url) count[siteOf(url)]++
  }
  if (count.page > count.youtube + count.other) return 'page'
  return count.youtube > count.page + count.other ? 'youtube' : null
}

export function siteOf(url: string): 'page' | 'youtube' | 'other' {
  const host = new URL(url).hostname
  if (/(^|\.)(naver\.com|daum\.net|fmkorea\.com)$/.test(host)) return 'page'
  return /(^|\.)youtube\.com$/.test(host) ? 'youtube' : 'other'
}

/** 링크 없이 붙여넣은 글을 저장할 때 링크 대신 쓰는 이름표 */
export const newPasteKey = () => `paste:${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

/** 링크가 있으면 그대로, 링크 없이 붙여넣은 글이면 null */
export const linkOf = (url: string): string | null => (url.startsWith('paste:') ? null : url)

/** 복사한 목록 페이지에서 기사·글로 가는 링크만 골라 제목으로 쓴다 (메뉴 링크는 뺀다). */
export function articlesInPage(html: string): PastedComment[] {
  const titles = new Map<string, string>()
  for (const a of new DOMParser().parseFromString(html, 'text/html').querySelectorAll('a[href]')) {
    const href = a.getAttribute('href')!
    const url = cleanUrl(href)
    if (!url || !needsPaste(url) || pageKind(url) !== 'comment' || /\/article\/comment\//.test(href)) continue
    const title = ((a.querySelector('strong, h2, h3, h4') ?? a).textContent ?? '')
      .replace(/\s+/g, ' ')
      .trim()
      .replace(REPLY_COUNT, '')
    const short = new URL(url).hostname.endsWith('fmkorea.com') ? 2 : 8 // 기사 제목은 길다. '댓글 12' 같은 글자를 뺀다
    if (title.length >= short && !POST_NOISE.test(title) && !titles.has(url)) titles.set(url, title)
  }
  return unique([...titles.values()].map((t) => make([t], null, null)))
}

export function splitComments(text: string, mode: SplitMode = 'auto', now = new Date(), page = false): PastedComment[] {
  const raw = clean(text)
  if (page && mode === 'auto') {
    // 정렬 버튼이 있으면 그 앞은 기사다 (기사에도 '좋아요 12' 같은 버튼이 있다)
    const start = raw.findIndex((l) => SORT.test(l.trim()))
    for (const part of start > 0 ? [raw.slice(start), raw] : [raw]) {
      const comments = commentsInPage(part, now)
      if (comments.length) return comments
    }
  }
  let found: PastedComment[] = []
  if (mode === 'auto' || mode === 'time-first' || mode === 'time-last') {
    const lines: Line[] = []
    for (const r of raw) {
      const line = r.trim()
      if (!line) continue
      const time = parseTime(line, now)
      if (time) {
        lines.push({ ...time, author: null })
        continue
      }
      const inline = INLINE_HEAD.exec(line)
      const inlineTime = inline && parseTime(inline[2], now)
      if (inline && inlineTime) lines.push({ ...inlineTime, author: inline[1].trim() })
      else if (!NOISE.test(line)) lines.push(line)
    }
    if (lines.some((l) => typeof l !== 'string')) found = byTime(lines, mode)
    else if (mode !== 'auto') return []
  }
  if (!found.length) {
    const blocks =
      mode === 'line' || (mode !== 'blank' && !/\S[^\S\n]*\n[^\S\n]*\n\s*\S/.test(raw.join('\n')))
        ? raw
        : raw.join('\n').split(/\n[^\S\n]*\n/)
    found = blocks.map((b) => make(b.split('\n').map((l) => l.trim()), null, null)).filter((c) => c !== null)
  }
  return unique(found)
}

/** 같은 글을 같은 링크로 알아보게 다듬는다. http(s) 주소가 아니면 null. */
export function cleanUrl(value: string): string | null {
  let u: URL
  try {
    u = new URL(value.trim())
  } catch {
    return null
  }
  if (!/^https?:$/.test(u.protocol)) return null
  const video =
    u.hostname === 'youtu.be'
      ? u.pathname.slice(1)
      : /(^|\.)youtube\.com$/.test(u.hostname)
        ? (u.searchParams.get('v') ?? /^\/shorts\/([\w-]+)/.exec(u.pathname)?.[1])
        : null
  if (video) return `https://www.youtube.com/watch?v=${encodeURIComponent(video)}`
  // 네이버 기사: 댓글만 보는 화면과 기사 화면을 같은 글로 본다
  const article = /\.naver\.com$/.test(u.hostname) && /\/article\/(?:comment\/)?(\d+\/\d+)/.exec(u.pathname)
  if (article) return `https://${u.hostname}/article/${article[1]}`
  u.hash = ''
  // 아는 커뮤니티는 쪽 번호를 떼어 1쪽, 2쪽을 같은 게시판으로 본다
  const drop = /(^|\.)(dcinside|ruliweb|fmkorea)\.com$/.test(u.hostname) ? /^(utm_|fbclid$|gclid$|page$|cpage$)/ : /^(utm_|fbclid$|gclid$)/
  for (const k of [...u.searchParams.keys()]) if (drop.test(k)) u.searchParams.delete(k)
  return u.toString()
}

/** 주소를 보고 게시글 목록(post)인지 글 하나(comment)인지 정한다. 모르는 사이트면 null. */
export function pageKind(value: string): PasteKind | null {
  const clean = cleanUrl(value)
  if (!clean) return null
  const { hostname: host, pathname: path, searchParams: q } = new URL(clean)
  const site = (domain: string) => host === domain || host.endsWith(`.${domain}`)
  const kind = (single: boolean): PasteKind => (single ? 'comment' : 'post')
  if (site('youtube.com')) return kind(q.has('v') || /^\/(live|post)\//.test(path))
  if (site('dcinside.com')) return kind(/\/board\/view\/?$/.test(path) || /\/board\/[\w-]+\/\d+\/?$/.test(path))
  if (site('ruliweb.com')) return kind(/\/read\/\d+/.test(path))
  if (site('fmkorea.com')) return kind(/\/\d+\/?$/.test(path) || q.has('document_srl'))
  if (/(^|\.)(news|entertain|sports)\.naver\.com$/.test(host)) return kind(/\/article\//.test(path))
  if (host === 'v.daum.net') return 'comment'
  if (host === 'news.daum.net') return 'post'
  return null
}
