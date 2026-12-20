// local 모드 분석 실행. 분석은 서버가 뒤에서 돌리고, 여기서는 작업 번호로 진행 상황을 물어
// 끝나면 결과를 IndexedDB 에 저장한다. 작업 번호를 저장해 두므로 새로고침해도 이어서 볼 수 있다.
import { API } from '../api/http'
import type { JobRow, SentinelDB } from './db'
import { linkOf, type PasteKind, type PastedComment } from './paste'
import { appendPasted, latestItems, pastedIds, saveAnalysis, type AnalyzeDone, type AnalyzeItem, type AnalyzeMeta } from './save'

const POLL_MS = 1000
const RETRY_MS = 3000

export interface Progress {
  stage: 'collect' | 'classify' | 'waiting' | 'saving' | 'reconnecting'
  done: number
  total: number
  waitSeconds?: number
}

export class AnalyzeFailed extends Error {
  code: string
  /** 링크로 읽지 못한 이유의 종류. 링크 문제가 아니면 null */
  reason: string | null
  constructor(code: string, message: string, reason: string | null = null) {
    super(message)
    this.code = code
    this.reason = reason
  }
}

export interface AnalyzeResult {
  siteId: number
  done: AnalyzeDone
}

export interface PasteInput {
  url: string // 원래 글의 링크. 없으면 newPasteKey() 로 만든 이름표
  title: string | null
  kind: PasteKind
  comments: PastedComment[]
  /** 게시글 제목 → 그 글의 주소 (복사한 글에 링크가 있을 때) */
  links?: Map<string, string>
}

interface JobState {
  events: { event: string; data: unknown }[]
  next: number
  progress: { stage: string; done?: number; total?: number; seconds?: number } | null
  finished: boolean
}

export function startLink(database: SentinelDB, url: string): Promise<JobRow> {
  return create(database, '/analyze/jobs', { url }, { kind: 'link', url, title: null })
}

/** 붙여넣은 댓글 분석. 이 링크에서 이미 분석한 댓글은 다시 보내지 않는다 (무료 한도를 아낀다). */
export async function startPaste(database: SentinelDB, input: PasteInput): Promise<JobRow> {
  const known = await pastedIds(database, input.url)
  const items = input.comments
    .filter((c) => !known.has(c.id))
    .map((c) => ({
      id: c.id,
      body: c.body,
      author: c.author,
      posted_at: c.postedAt,
      url: input.kind === 'post' ? (input.links?.get(c.body) ?? null) : null,
    }))
  if (!items.length) throw new AnalyzeFailed('NO_NEW', '모두 이미 분석한 글입니다.')
  return create(
    database,
    '/analyze/jobs/paste',
    { url: linkOf(input.url), title: input.title, kind: input.kind, items },
    { kind: 'paste', url: input.url, title: input.title },
  )
}

/** 저장해 둔 글을 지금 설정된 AI 로 다시 판정한다. 같은 글이라 AI 끼리 비교할 수 있다. */
export async function startRejudge(database: SentinelDB, siteId: number): Promise<JobRow> {
  const site = await database.sites.get(siteId)
  const rows = (await latestItems(database, siteId)).filter((r) => r.body)
  if (!site || !rows.length) throw new AnalyzeFailed('NO_ITEMS', '다시 판정할 글이 없습니다.')
  const items = rows.map((r) => ({
    id: r.externalId, body: r.body, author: r.author, posted_at: r.postedAt, url: r.url,
  }))
  return create(
    database,
    '/analyze/jobs/paste',
    { url: linkOf(site.url), title: site.title, kind: site.kind === 'board' ? 'post' : 'comment', items },
    { kind: 'rejudge', url: site.url, title: site.title },
  )
}

async function create(
  database: SentinelDB,
  path: string,
  payload: unknown,
  info: Pick<JobRow, 'kind' | 'url' | 'title'>,
): Promise<JobRow> {
  let res: Response
  try {
    res = await fetch(`${API}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  } catch (e) {
    throw new AnalyzeFailed('NETWORK', `서버에 연결할 수 없습니다. (${String(e)})`)
  }
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { message?: string } | null
    const msg =
      res.status === 422
        ? '링크와 입력한 내용을 확인하세요.'
        : (body?.message ?? `요청이 실패했습니다 (${res.status})`)
    throw new AnalyzeFailed('HTTP_' + res.status, msg)
  }
  const { job_id } = (await res.json()) as { job_id: string }
  const job: JobRow = { id: job_id, ...info, startedAt: new Date().toISOString() }
  await database.jobs.add(job)
  return job
}

/**
 * 작업이 끝날 때까지 따라가고 결과를 저장한다.
 * 다른 창이 먼저 저장했거나 취소한 작업이면 null (같은 결과를 두 번 저장하지 않는다).
 */
export async function followJob(
  database: SentinelDB,
  job: JobRow,
  onProgress: (p: Progress) => void,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<AnalyzeResult | null> {
  let meta: AnalyzeMeta | null = null
  const items: AnalyzeItem[] = []
  let after = 0
  for (;;) {
    const state = await readJob(job.id, after)
    if (state === 'gone') {
      // 번호가 아직 남아 있는데 서버에 없으면, 서버가 다시 켜졌거나 보관 시간이 지난 것이다
      if (!(await forget(database, job.id))) return null
      throw new AnalyzeFailed('LOST', '서버가 다시 시작됐거나 보관 시간(24시간)이 지나 분석 결과가 사라졌습니다. 다시 분석해 주세요.')
    }
    if (state === 'offline') {
      if (!(await database.jobs.get(job.id))) return null
      onProgress({ stage: 'reconnecting', done: items.length, total: meta?.total ?? 0 })
      await wait(RETRY_MS)
      continue
    }
    after = state.next
    for (const { event, data } of state.events) {
      if (event === 'meta') meta = withKey(data as AnalyzeMeta, job)
      else if (event === 'items') items.push(...(data as AnalyzeItem[]))
      else if (event === 'error') {
        const d = data as { code: string; message: string; reason?: string | null }
        const mine = await forget(database, job.id)
        await removeJob(job.id)
        if (!mine) return null
        throw new AnalyzeFailed(d.code, d.message, d.reason ?? null)
      } else if (event === 'done') {
        if (!meta) throw new AnalyzeFailed('PROTOCOL', '서버 응답 순서가 올바르지 않습니다.')
        onProgress({ stage: 'saving', done: items.length, total: meta.total })
        const done = data as AnalyzeDone
        if (done.stopped && done.summary.classified === 0) {
          // 하나도 판정하지 못했으면 저장하지 않는다 (앞 결과를 빈 결과로 덮지 않게)
          const mine = await forget(database, job.id)
          await removeJob(job.id)
          if (!mine) return null
          throw new AnalyzeFailed('STOPPED', `${stoppedWhy(done)} 한 건도 판정하지 못해 저장하지 않았습니다.`)
        }
        const siteId = await saveOnce(database, job, meta, items, done)
        await removeJob(job.id) // 저장했으니 서버에서 지운다
        return siteId === null ? null : { siteId, done }
      }
    }
    onProgress(toProgress(state, meta, items.length))
    await wait(POLL_MS)
  }
}

/** 분석이 중간에 멈춘 이유 */
export function stoppedWhy(done: AnalyzeDone): string {
  if (done.stopped === 'budget') return '오늘 쓸 수 있는 AI 한도를 다 썼습니다.'
  if (done.stopped === 'error') return `AI 를 부르지 못했습니다. (${done.stop_detail ?? '원인 모름'})`
  return 'AI 서버가 혼잡합니다.'
}

/** 취소. 서버에 닿지 않으면 false (서버 쪽 작업은 계속될 수 있다). */
export async function cancelJob(database: SentinelDB, job: JobRow): Promise<boolean> {
  await forget(database, job.id)
  return removeJob(job.id)
}

/** 링크 없이 붙여넣은 글은 서버가 링크를 모르므로 이름표를 채운다 */
function withKey(meta: AnalyzeMeta, job: JobRow): AnalyzeMeta {
  return meta.url && job.kind !== 'rejudge' ? meta : { ...meta, url: job.url }
}

function toProgress(state: JobState, meta: AnalyzeMeta | null, received: number): Progress {
  const p = state.progress
  if (p?.stage === 'waiting') {
    return { stage: 'waiting', done: received, total: meta?.total ?? 0, waitSeconds: p.seconds }
  }
  if (!meta) return { stage: 'collect', done: p?.done ?? 0, total: p?.total ?? 0 }
  return { stage: 'classify', done: p?.stage === 'classify' ? (p.done ?? 0) : 0, total: meta.total }
}

async function readJob(id: string, after: number): Promise<JobState | 'gone' | 'offline'> {
  try {
    const res = await fetch(`${API}/analyze/jobs/${id}?after=${after}`)
    if (res.status === 404) return 'gone'
    return res.ok ? ((await res.json()) as JobState) : 'offline'
  } catch {
    return 'offline'
  }
}

async function removeJob(id: string): Promise<boolean> {
  try {
    const res = await fetch(`${API}/analyze/jobs/${id}`, { method: 'DELETE' })
    return res.ok || res.status === 404
  } catch {
    return false // 저장을 마친 뒤라면 서버가 24시간 뒤에 스스로 지운다
  }
}

/** 작업 번호를 지운다. 이미 없었으면(다른 창이 처리했으면) false */
function forget(database: SentinelDB, id: string): Promise<boolean> {
  return database.transaction('rw', database.jobs, async () => {
    const found = await database.jobs.get(id)
    await database.jobs.delete(id)
    return found !== undefined
  })
}

/** 번호 지우기와 결과 저장을 한 번에 한다. 창을 여러 개 열어 두어도 한 창만 저장한다. */
function saveOnce(
  database: SentinelDB,
  job: JobRow,
  meta: AnalyzeMeta,
  items: AnalyzeItem[],
  done: AnalyzeDone,
): Promise<number | null> {
  const { jobs, sites, snapshots, items: rows } = database
  return database.transaction('rw', [jobs, sites, snapshots, rows], async () => {
    if (!(await jobs.get(job.id))) return null
    await jobs.delete(job.id)
    return job.kind === 'paste'
      ? appendPasted(database, meta, items, done)
      : saveAnalysis(database, meta, items, done, job.kind === 'rejudge')
  })
}
