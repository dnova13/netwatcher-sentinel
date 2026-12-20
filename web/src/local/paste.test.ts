import { describe, expect, it } from 'vitest'
import { localSource } from '../data/localSource'
import { SentinelDB } from './db'
import { cleanUrl, needsPaste, pageKind, parseTime, splitComments, splitPosts } from './paste'
import { appendPasted, pastedIds, type AnalyzeDone, type AnalyzeItem, type AnalyzeMeta } from './save'

const NOW = new Date('2026-12-20T12:00:00+09:00')
const brief = (text: string, mode?: Parameters<typeof splitComments>[1]) =>
  splitComments(text, mode, NOW).map((c) => [c.author, c.body])

describe('댓글 나누기 (지어낸 글)', () => {
  it('유튜브 모양: 닉네임 → 시간 → 본문', () => {
    const text = `댓글 1,234개
정렬 기준
@aaa-1
3일 전(수정됨)
첫 댓글
둘째 줄

12

답글

답글 3개
@bbb
2주 전
@aaa-1 그건 아니죠 3:24 보세요
1.2천
답글`
    expect(brief(text)).toEqual([
      ['@aaa-1', '첫 댓글\n둘째 줄'],
      ['@bbb', '@aaa-1 그건 아니죠 3:24 보세요'],
    ])
    const [a, b] = splitComments(text, 'auto', NOW)
    expect(a.postedAt).toBe('2026-12-17T03:00:00.000Z')
    expect(b.postedAt).toBeNull() // '2주 전'은 날짜가 부정확해 비운다
  })

  it('DC 모양: 닉네임 → 본문 → 시간, 이모티콘만 있으면 뺀다', () => {
    const text = `ㅇㅇ(118.235)
재밌네
12.20 01:02:03
고닉
두 줄
댓글
12.19 23:10:00삭제
ㅇㅇ(1.2)
12.19 22:00:00`
    expect(brief(text)).toEqual([['ㅇㅇ(118.235)', '재밌네'], ['고닉', '두 줄\n댓글']])
    expect(splitComments(text, 'auto', NOW)[0].postedAt).toBe('2026-12-19T16:02:00.000Z')
  })

  it('네이버 모양: 버튼 글자를 거른다', () => {
    const text = `abcd****
댓글모음
옵션 열기
기사 잘 봤습니다
2026.12.20. 09:30
답글0
공감/비공감
공감3
비공감0
efgh****
별로네요
2026.12.20. 오후 1:05
답글쓰기`
    expect(brief(text)).toEqual([['abcd****', '기사 잘 봤습니다'], ['efgh****', '별로네요']])
  })

  it('닉네임과 시간이 한 줄에 있는 모양', () => {
    expect(brief('철수\t2026-12-19 10:00\n좋아요\n영희  2026-12-19 10:05\n싫어요')).toEqual([
      ['철수', '좋아요'],
      ['영희', '싫어요'],
    ])
  })

  it('시간이 없으면 빈 줄, 빈 줄도 없으면 한 줄씩', () => {
    expect(brief('첫째\n이어서\n\n둘째')).toEqual([[null, '첫째\n이어서'], [null, '둘째']])
    expect(brief('첫째\n둘째')).toEqual([[null, '첫째'], [null, '둘째']])
    expect(brief('첫째\n\n둘째\n셋째', 'line')).toHaveLength(3)
    expect(brief('  \n ')).toEqual([])
  })

  it('겹쳐 붙여넣은 댓글은 한 번만, ID 는 다시 붙여도 같다', () => {
    const t = '@a\n3일 전\n안녕\n'
    expect(splitComments(t + t, 'auto', NOW)).toHaveLength(1)
    const later = splitComments(t.replace('3일', '4일'), 'auto', new Date(NOW.getTime() + 864e5))
    expect(later[0].id).toBe(splitComments(t, 'auto', NOW)[0].id)
  })

  it('시간이 아닌 숫자는 시간으로 보지 않는다', () => {
    for (const s of ['3.5', '3:24', '99.99 10:00', '10/10', '3일 전에 봤다']) expect(parseTime(s, NOW)).toBeNull()
    expect(parseTime('12.31 10:00', NOW)!.postedAt).toBe('2025-12-31T01:00:00.000Z') // 미래면 작년
  })
})

it('링크 다듬기', () => {
  expect(cleanUrl('https://youtu.be/abc?si=x')).toBe('https://www.youtube.com/watch?v=abc')
  expect(cleanUrl('https://m.youtube.com/watch?v=abc&t=3')).toBe('https://www.youtube.com/watch?v=abc')
  expect(cleanUrl('https://a.com/b?id=1&utm_source=x#c')).toBe('https://a.com/b?id=1')
  expect(cleanUrl('javascript:alert(1)')).toBeNull()
})

it('다시 붙여넣으면 앞 결과에 더한다', async () => {
  const database = new SentinelDB('paste-' + Math.random())
  const url = 'https://a.com/1'
  const meta = (title: string | null): AnalyzeMeta => ({
    url, platform: 'manual', kind: 'comment', post: { external_id: 'x', url, title, posted_at: null },
    total: 1, limit: 1000, limit_reached: false, model: 'm', prompt_version: 'v',
  })
  const item = (id: string, polarity: '긍정' | '부정', flag: string | null = null): AnalyzeItem => ({
    external_id: id, kind: 'comment', url, parent_external_id: null, body: id, posted_at: null, status: 'ok',
    classification: { polarity, primary: null, emotions: [], intensity: 1, legal_flag: flag, legal_reason: null, confidence: 1 },
  })
  const done: AnalyzeDone = {
    summary: { classified: 1, failed: 0, polarity: { 긍정: 0, 중립: 0, 부정: 0 }, emotions: {}, intensity: {}, legal_flags: {} },
    limit_reached: false, stopped: null, models: {}, seconds: 1, analyzed_at: '2026-12-20T00:00:00Z',
  }
  const failed = { ...item('c', '긍정'), classification: null, status: 'error' }
  const id = await appendPasted(database, meta('제목'), [item('a', '긍정'), failed], done)
  expect(await pastedIds(database, url)).toEqual(new Set(['a'])) // 실패한 댓글은 다시 보낸다
  expect(await appendPasted(database, meta(null), [item('b', '부정', '모욕'), item('c', '긍정')], done)).toBe(id)

  const source = localSource(database)
  const d = await source.getDashboard(String(id))
  expect(d.site).toMatchObject({ title: '제목', manual: true, total: 3 })
  expect(d.summary.polarity).toEqual({ 긍정: 2, 중립: 0, 부정: 1 })
  expect(await source.listItems(String(id))).toHaveLength(3)
  expect(await source.listFlagged()).toHaveLength(1)
})

describe('게시글 목록 나누기 (지어낸 글)', () => {
  const posts = (text: string, o = {}) =>
    splitPosts(text, 'auto', { now: NOW, ...o }).map((c) => [c.author, c.body])

  it('표 모양: 번호·말머리·조회수·공지를 뺀다', () => {
    const text = `번호\t말머리\t제목\t글쓴이\t작성일\t조회\t추천
공지\t공지\t이용 안내 [3]\t운영자\t25.01.01\t9999\t10
1234\t일반\t오늘 경기 봤냐 [12]\tㅇㅇ(1.2)\t09:30\t33\t0
1233\t질문\tㅋㅋ\t고닉\t12.19\t1,204\t5`
    expect(posts(text)).toEqual([['ㅇㅇ(1.2)', '오늘 경기 봤냐'], ['고닉', 'ㅋㅋ']])
    const [a, b] = splitPosts(text, 'auto', { now: NOW })
    expect(a.postedAt).toBe('2026-12-20T00:30:00.000Z')
    expect(b.postedAt).toBe('2026-12-18T15:00:00.000Z')
  })

  it('칸마다 줄이 바뀌어도, 추천·조회가 날짜 앞에 있어도 된다', () => {
    expect(posts('77\n유머\n웃긴 이야기 (4)\n철수\n12\n345\n2026.12.18\n76\n유머\n둘째 글\n영희\n0\n5\n2026.12.17')).toEqual([
      ['철수', '웃긴 이야기'],
      ['영희', '둘째 글'],
    ])
  })

  it('유튜브 목록: 영상 길이를 작성 시각으로 보지 않는다', () => {
    const text = '12:34\n지금 재생 중\n겨울 여행 | 1편\n여행채널\n조회수 1.2만회\n3일 전\n1:02:03\n겨울 여행 | 2편\n여행채널\n조회수 900회\n2주 전'
    expect(posts(text, { youtube: true })).toEqual([['여행채널', '겨울 여행 | 1편'], ['여행채널', '겨울 여행 | 2편']])
  })

  it('작성일이 없으면 한 줄에 제목 하나, 날짜 표기가 바뀌어도 ID 는 같다', () => {
    expect(posts('첫 글\n\n둘째 글')).toEqual([[null, '첫 글'], [null, '둘째 글']])
    const id = (d: string) => splitPosts(`1\t일반\t글\t닉\t${d}`, 'auto', { now: NOW })[0].id
    expect(id('09:30')).toBe(id('12.20'))
  })
})

it('주소로 게시글 목록과 글 하나를 구분한다', () => {
  const post = [
    'https://gall.dcinside.com/board/lists/?id=x', 'https://gall.dcinside.com/mgallery/board/lists/?id=x&page=2',
    'https://m.dcinside.com/board/x', 'https://bbs.ruliweb.com/community/board/300143', 'https://www.fmkorea.com/humor',
    'https://www.youtube.com/@channel/videos', 'https://www.youtube.com/results?search_query=a', 'https://news.naver.com/section/100',
  ]
  const comment = [
    'https://gall.dcinside.com/board/view/?id=x&no=1', 'https://m.dcinside.com/board/x/1',
    'https://bbs.ruliweb.com/community/board/300143/read/1', 'https://www.fmkorea.com/123', 'https://www.fmkorea.com/best/123',
    'https://youtu.be/abc', 'https://www.youtube.com/shorts/abc', 'https://n.news.naver.com/article/001/01', 'https://v.daum.net/v/2026',
  ]
  expect(post.map(pageKind)).toEqual(post.map(() => 'post'))
  expect(comment.map(pageKind)).toEqual(comment.map(() => 'comment'))
  expect(pageKind('https://example.com/a')).toBeNull()
  expect(pageKind('https://blog.naver.com/a/1')).toBeNull()
  expect(cleanUrl('https://gall.dcinside.com/board/lists/?id=x&page=2')).toBe('https://gall.dcinside.com/board/lists/?id=x')
})

describe('전체 선택으로 복사한 페이지 (지어낸 글)', () => {
  const page = (text: string) => splitComments(text, 'auto', NOW, true).map((c) => [c.author, c.body])

  it('네이버 모양: 기사·메뉴·관련 기사를 빼고 댓글만', () => {
    const text = `본문 바로가기
뉴스
정치
지어낸 기사 제목입니다
입력2026.12.20. 오전 9:00
2026.12.20. 오전 9:05
기사 첫 문단입니다.
좋아요 12
댓글 3
댓글 정책 안내
순공감순
최신순
공감비율순
abcd****
댓글모음
옵션 열기
첫 댓글입니다
둘째 줄
2026.12.20. 09:30
답글2
공감/비공감
공감13
비공감1
efgh****
옵션 열기
작성자에 의해 삭제된 댓글입니다.
2026.12.20. 09:40
답글0
닉네임사용자
옵션 열기
좋아요
2026.12.20. 10:00
답글쓰기
공감0
비공감0
댓글 더보기
이 기사도 보세요
다른 기사 제목
3시간 전
또 다른 기사 제목
2026.12.19. 11:00`
    expect(page(text)).toEqual([
      ['abcd****', '첫 댓글입니다\n둘째 줄'],
      ['닉네임사용자', '좋아요'],
    ])
    expect(splitComments(text, 'auto', NOW, true)[0].postedAt).toBe('2026-12-20T00:30:00.000Z')
  })

  it('댓글 머리가 없어도 가려진 아이디부터 본다', () => {
    const text = '메뉴\n로그인\n기사 문단\nabcd****\n댓글 내용\n2026.12.20. 09:30\n답글0'
    expect(page(text)).toEqual([['abcd****', '댓글 내용']])
  })

  it('다음 모양: 작성자 → 시각 → 본문 → 버튼', () => {
    const text = `지어낸 기사
입력 2026. 12. 20. 09:00
기사 문단
전체 댓글 2
추천순
최신순
하늘
2시간 전
첫 댓글
댓글 찬성하기 12
댓글 비추천하기 3
답글 1
바다
2026. 12. 20. 08:10
둘째 댓글
두 줄
답글 달기
추천 뉴스
관련 기사 제목
1시간 전`
    expect(page(text)).toEqual([['하늘', '첫 댓글'], ['바다', '둘째 댓글\n두 줄']])
  })

  it('버튼이 하나도 없으면 원래 방식으로 나눈다', () => {
    expect(page('하늘\n2시간 전\n첫 댓글')).toEqual([['하늘', '첫 댓글']])
  })
})

it('전체 복사로 분석할 사이트와 네이버 기사 주소', () => {
  for (const u of ['https://n.news.naver.com/article/001/01', 'https://v.daum.net/v/1', 'https://www.fmkorea.com/1', 'https://news.naver.com/section/100'])
    expect(needsPaste(u)).toBe(true)
  for (const u of ['https://gall.dcinside.com/board/lists/?id=x', 'https://youtu.be/a', 'https://blog.naver.com/a', 'https://a.com', 'x'])
    expect(needsPaste(u)).toBe(false)
  expect(cleanUrl('https://n.news.naver.com/mnews/article/comment/001/0012?sid=100')).toBe('https://n.news.naver.com/article/001/0012')
})
