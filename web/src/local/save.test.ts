import { beforeEach, describe, expect, it } from 'vitest'
import { localSource } from '../data/localSource'
import { SentinelDB } from './db'
import { deleteSite, saveAnalysis, type AnalyzeDone, type AnalyzeItem, type AnalyzeMeta } from './save'

const URL = 'https://www.youtube.com/watch?v=abc'

function meta(): AnalyzeMeta {
  return {
    url: URL,
    platform: 'youtube',
    kind: 'comment',
    post: { external_id: 'abc', url: URL, title: '영상', posted_at: null },
    total: 3,
    limit: 1000,
    limit_reached: false,
    model: 'groq:m',
    prompt_version: 'v3',
  }
}

function it_(id: string, polarity: '긍정' | '부정' | '중립', flag: string | null = null): AnalyzeItem {
  return {
    external_id: id,
    kind: 'comment',
    url: null,
    parent_external_id: null,
    body: `본문 ${id}`,
    posted_at: '2026-12-18T03:00:00Z',
    status: 'ok',
    classification: {
      polarity,
      primary: null,
      emotions: polarity === '부정' ? ['혐오'] : [],
      intensity: flag ? 3 : 1,
      legal_flag: flag,
      legal_reason: flag ? '경멸' : null,
      confidence: 0.9,
    },
    ...(flag ? { author: { display: `닉-${id}`, platform_id: `UC${id}` } } : {}),
  }
}

function done(at: string, pol: { 긍정: number; 중립: number; 부정: number }): AnalyzeDone {
  return {
    summary: {
      classified: pol.긍정 + pol.중립 + pol.부정,
      failed: 0,
      polarity: pol,
      emotions: {},
      intensity: {},
      legal_flags: {},
    },
    limit_reached: false,
    stopped: null, models: {}, seconds: 1,
    analyzed_at: at,
  }
}

let database: SentinelDB

beforeEach(async () => {
  database = new SentinelDB('test-' + Math.random())
  await database.open()
})

describe('local 저장', () => {
  it('저장한 결과로 사이트 목록·대시보드·목록·법적 검토 항목를 만든다', async () => {
    const siteId = await saveAnalysis(
      database,
      meta(),
      [it_('a', '긍정'), it_('b', '부정', '모욕'), it_('c', '중립')],
      done('2026-12-19T00:00:00Z', { 긍정: 1, 중립: 1, 부정: 1 }),
    )
    const src = localSource(database)
    const sites = await src.listSites()
    expect(sites).toHaveLength(1)
    expect(sites[0]).toMatchObject({ id: String(siteId), title: '영상', classified: 3, kind: 'post' })

    const d = await src.getDashboard(String(siteId))
    expect(d.daily).toEqual([{ day: '2026-12-18', 긍정: 1, 중립: 1, 부정: 1 }])
    expect(d.snapshots).toHaveLength(1)

    expect(await src.listItems(String(siteId), '부정')).toHaveLength(1)

    const flagged = await src.listFlagged()
    expect(flagged).toHaveLength(1)
    expect(flagged[0]).toMatchObject({
      author: '닉-b',
      authorId: 'UCb',
      legalFlag: '모욕',
      legalReason: '경멸',
      itemUrl: `${URL}&lc=b`,
    })
  })

  it('다시 분석하면 스냅샷은 쌓이고, 이전 항목은 지우되 법적 검토 항목는 남긴다', async () => {
    const siteId = await saveAnalysis(
      database,
      meta(),
      [it_('a', '긍정'), it_('b', '부정', '모욕')],
      done('2026-12-19T00:00:00Z', { 긍정: 1, 중립: 0, 부정: 1 }),
    )
    // 두 번째 분석: b 는 삭제되어 안 보이고, c 가 새로 플래그
    await saveAnalysis(
      database,
      meta(),
      [it_('a', '긍정'), it_('c', '부정', '협박')],
      done('2026-12-19T06:00:00Z', { 긍정: 1, 중립: 0, 부정: 1 }),
    )
    const src = localSource(database)
    expect(await database.sites.count()).toBe(1)
    const d = await src.getDashboard(String(siteId))
    expect(d.snapshots.map((s) => s.analyzedAt)).toEqual(['2026-12-19T00:00:00Z', '2026-12-19T06:00:00Z'])
    // 목록은 최신 분석 항목만
    expect((await src.listItems(String(siteId))).map((i) => i.body)).toEqual(['본문 a', '본문 c'])
    // 법적 검토 항목는 예전 b 와 새 c 모두
    expect((await src.listFlagged()).map((f) => f.legalFlag).sort()).toEqual(['모욕', '협박'])

    // 같은 댓글이 다시 플래그되면 중복으로 쌓이지 않는다
    await saveAnalysis(
      database,
      meta(),
      [it_('c', '부정', '협박')],
      done('2026-12-19T09:00:00Z', { 긍정: 0, 중립: 0, 부정: 1 }),
    )
    expect(await src.listFlagged()).toHaveLength(2)
  })

  it('사이트를 지우면 스냅샷·항목도 지운다', async () => {
    const siteId = await saveAnalysis(database, meta(), [it_('b', '부정', '모욕')], done('2026-12-19T00:00:00Z', { 긍정: 0, 중립: 0, 부정: 1 }))
    await deleteSite(database, siteId)
    expect(await database.sites.count()).toBe(0)
    expect(await database.snapshots.count()).toBe(0)
    expect(await database.items.count()).toBe(0)
  })
})
