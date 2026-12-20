import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cancelJob, followJob, startLink, startPaste, startRejudge, type Progress } from './analyze'
import { SentinelDB } from './db'

const URL = 'https://example.test/1'
const META = {
  url: URL, platform: 'ruliweb', kind: 'comment', total: 1, limit: 1000, limit_reached: false,
  model: 'm', prompt_version: 'v3', post: { external_id: '1', url: URL, title: '글', posted_at: null },
}
const ITEM = {
  external_id: 'c1', kind: 'comment', url: null, parent_external_id: null, body: '좋아요', posted_at: null,
  status: 'ok', classification: null,
}
const DONE = {
  summary: { classified: 1, failed: 0, polarity: { 긍정: 1, 부정: 0, 중립: 0 }, emotions: {}, intensity: {}, legal_flags: {} },
  limit_reached: false, stopped: null, models: { 'groq:a': 1 }, seconds: 2, analyzed_at: '2026-12-20T00:00:00Z',
}
const EVENTS = [
  { event: 'meta', data: META },
  { event: 'items', data: [ITEM] },
  { event: 'done', data: DONE },
]

/** 서버 흉내. ready 개의 이벤트까지만 보이고, job 이 false 면 404 */
const server = { job: false, ready: 0, down: false, events: EVENTS as { event: string; data: unknown }[] }
const now = () => Promise.resolve()
let database: SentinelDB
let n = 0

beforeEach(() => {
  database = new SentinelDB(`analyze-test-${n++}`)
  Object.assign(server, { job: false, ready: 0, down: false, events: EVENTS })
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (server.down) throw new TypeError('offline')
    if (init?.method === 'POST') {
      server.job = true
      return Response.json({ job_id: 'j1' }, { status: 202 })
    }
    if (!server.job) return Response.json({}, { status: 404 })
    if (init?.method === 'DELETE') {
      server.job = false
      return new Response(null, { status: 204 })
    }
    const after = Number(path.split('after=')[1])
    return Response.json({
      events: server.events.slice(after, server.ready), next: server.ready, progress: null,
      finished: server.ready === server.events.length,
    })
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('서버가 뒤에서 돌리는 분석', () => {
  it('새로고침하면 남은 작업 번호로 처음부터 다시 받아 저장하고 서버에서 지운다', async () => {
    const started = await startLink(database, URL)
    server.ready = 2
    // 첫 화면: 따라가다가 새로고침으로 끊긴다
    await expect(followJob(database, started, () => {}, () => Promise.reject(new Error('새로고침')))).rejects.toThrow('새로고침')
    server.ready = 3
    const job = (await database.jobs.toArray())[0]
    const result = await followJob(database, job, () => {}, now)
    expect(result?.done.stopped).toBeNull()
    expect(await database.items.count()).toBe(1)
    expect(await database.jobs.count()).toBe(0)
    expect(server.job).toBe(false)
  })

  it('창 두 개가 같은 작업을 보고 있어도 한 번만 저장한다', async () => {
    const job = await startLink(database, URL)
    server.ready = 3
    const results = await Promise.all([followJob(database, job, () => {}, now), followJob(database, job, () => {}, now)])
    expect(results.filter(Boolean)).toHaveLength(1)
    expect(await database.snapshots.count()).toBe(1)
  })

  it('연결이 끊기면 기다렸다가 이어서 받는다', async () => {
    const job = await startLink(database, URL)
    server.down = true
    server.ready = 3
    const seen: Progress['stage'][] = []
    const result = await followJob(database, job, (p) => seen.push(p.stage), async () => {
      server.down = false
    })
    expect(seen).toContain('reconnecting')
    expect(result).not.toBeNull()
  })

  it('서버가 다시 켜져 작업이 사라졌으면 알리고 번호를 지운다', async () => {
    const job = await startLink(database, URL)
    server.job = false
    await expect(followJob(database, job, () => {}, now)).rejects.toMatchObject({ code: 'LOST' })
    expect(await database.jobs.count()).toBe(0)
  })

  it('취소하면 저장하지 않고 오류로도 알리지 않는다', async () => {
    const job = await startLink(database, URL)
    expect(await cancelJob(database, job)).toBe(true)
    expect(await followJob(database, job, () => {}, now)).toBeNull()
    expect(await database.sites.count()).toBe(0)
  })

  it('링크 없이 붙여넣은 글은 이름표로 저장하고, 이어서 붙여넣으면 앞 결과에 더한다', async () => {
    server.events = [{ event: 'meta', data: { ...META, url: null, platform: 'manual' } }, ...EVENTS.slice(1)]
    server.ready = 3
    const comment = { id: 'c1', body: '좋아요', author: null, postedAt: null }
    for (const id of ['c1', 'c2']) {
      server.events[1] = { event: 'items', data: [{ ...ITEM, external_id: id }] }
      const job = await startPaste(database, { url: 'paste:a', title: null, kind: 'comment', comments: [{ ...comment, id }] })
      await followJob(database, job, () => {}, now)
    }
    expect((await database.sites.toArray()).map((s) => s.url)).toEqual(['paste:a'])
    expect(await database.items.count()).toBe(2)
  })

  it('같은 글을 다시 판정하면 분석이 하나 더 쌓이고, 판정하지 못한 글과 링크는 남는다', async () => {
    const site = await database.sites.count()
    server.events = [{ event: 'meta', data: { ...META, url: null } }, { event: 'items', data: [ITEM, { ...ITEM, external_id: 'c2' }] }, EVENTS[2]]
    server.ready = 3
    const comments = ['c1', 'c2'].map((id) => ({ id, body: '좋아요', author: null, postedAt: null }))
    await followJob(database, await startPaste(database, { url: 'paste:a', title: '내 글', kind: 'comment', comments }), () => {}, now)
    expect(site).toBe(0)
    const { id } = (await database.sites.toArray())[0]

    server.events = [{ event: 'meta', data: { ...META, post: { ...META.post, title: '딴 제목' } } }, { event: 'items', data: [{ ...ITEM, url: URL }] }, { event: 'done', data: { ...DONE, stopped: 'budget', models: { 'zai:b': 1 }, analyzed_at: '2026-12-20T01:00:00Z' } }]
    await followJob(database, await startRejudge(database, id!), () => {}, now)
    expect(await database.sites.toArray()).toMatchObject([{ url: 'paste:a', title: '글', manual: true }])
    expect((await database.snapshots.toArray()).map((s) => s.models)).toEqual([{ 'groq:a': 1 }, { 'zai:b': 1 }])
    expect((await database.items.toArray()).map((i) => [i.externalId, i.url])).toEqual([['c1', null], ['c2', null]])
  })

  it('한 건도 판정하지 못하면 저장하지 않고 이유를 알린다', async () => {
    const summary = { ...DONE.summary, classified: 0 }
    server.events = [EVENTS[0], { event: 'done', data: { ...DONE, summary, stopped: 'error', stop_detail: '인증 실패' } }]
    server.ready = 2
    await expect(followJob(database, await startLink(database, URL), () => {}, now)).rejects.toThrow('인증 실패')
    expect([await database.snapshots.count(), await database.jobs.count()]).toEqual([0, 0])
  })

  it('링크로 읽지 못한 이유를 그대로 전한다', async () => {
    const job = await startLink(database, URL)
    server.events = [{ event: 'error', data: { code: 'COLLECT_FAILED', message: '없는 글', reason: 'not_found' } }]
    server.ready = 1
    await expect(followJob(database, job, () => {}, now)).rejects.toMatchObject({ reason: 'not_found', message: '없는 글' })
    expect(server.job).toBe(false)
  })
})
