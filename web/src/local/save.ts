// 분석 1회 결과를 IndexedDB 에 저장한다.
import { summarize } from '../data/aggregate'
import type { Classification, Summary } from '../types'
import type { ItemRow, SentinelDB } from './db'

/** 서버가 보내는 meta 이벤트 */
export interface AnalyzeMeta {
  url: string
  platform: string
  kind: 'comment' | 'post'
  post: { external_id: string; url: string; title: string | null; posted_at: string | null }
  total: number
  limit: number
  limit_reached: boolean
  model: string
  prompt_version: string
}

/** items 이벤트 원소 */
export interface AnalyzeItem {
  external_id: string
  kind: 'comment' | 'post'
  url: string | null
  parent_external_id: string | null
  body: string
  posted_at: string | null
  status: string
  classification: (Omit<Classification, 'primary'> & { primary: string | null }) | null
  author?: { display: string | null; platform_id: string | null }
}

/** done 이벤트 */
export interface AnalyzeDone {
  summary: {
    classified: number
    failed: number
    polarity: Summary['polarity']
    emotions: Record<string, number>
    intensity: Record<string, number>
    legal_flags: Record<string, number>
  }
  limit_reached: boolean
  stopped: string | null
  stop_detail?: string | null
  models: Record<string, number>
  seconds: number
  analyzed_at: string
}

function toRow(i: AnalyzeItem, siteId: number, snapshotId: number): ItemRow {
  return {
    siteId,
    snapshotId,
    externalId: i.external_id,
    kind: i.kind,
    body: i.body,
    url: i.url,
    postedAt: i.posted_at,
    polarity: i.classification?.polarity ?? null,
    classification: i.classification
      ? { ...i.classification, legal_reason: i.classification.legal_reason ?? null }
      : null,
    flagged: i.classification?.legal_flag ? 1 : 0,
    author: i.author?.display ?? null,
    authorId: i.author?.platform_id ?? null,
  }
}

/**
 * 스냅샷과 항목을 저장한다. 용량을 아끼려고 이전 스냅샷의 항목은 지우되,
 * 법적 검토(법적 플래그) 항목은 남긴다 (나중에 원문이 지워져도 목록에 남도록).
 * 스냅샷 요약은 모두 남겨 추이 차트에 쓴다.
 */
export async function saveAnalysis(
  database: SentinelDB,
  meta: AnalyzeMeta,
  items: AnalyzeItem[],
  done: AnalyzeDone,
  rejudge = false,
): Promise<number> {
  return database.transaction('rw', database.sites, database.snapshots, database.items, async () => {
    const existing = await database.sites.where('url').equals(meta.url).first()
    const siteKind = meta.kind === 'post' ? 'board' : 'post'
    // 자동 증가 키라 add 직후에는 항상 숫자다
    const siteId: number =
      existing?.id ??
      ((await database.sites.add({
        url: meta.url,
        platform: meta.platform,
        title: meta.post.title,
        kind: siteKind,
        createdAt: done.analyzed_at,
        lastAnalyzedAt: null,
      })) as number)
    // 저장해 둔 글을 다시 판정할 때는 제목과 붙여넣은 글인지를 그대로 둔다
    await database.sites.update(
      siteId,
      rejudge
        ? { lastAnalyzedAt: done.analyzed_at }
        : { title: meta.post.title, lastAnalyzedAt: done.analyzed_at, manual: false },
    )
    const before = rejudge ? await latestItems(database, siteId) : []

    const snapshotId = (await database.snapshots.add({
      siteId,
      analyzedAt: done.analyzed_at,
      total: done.summary.classified,
      limitReached: done.limit_reached,
      stopped: done.stopped,
      model: meta.model,
      promptVersion: meta.prompt_version,
      models: done.models,
      seconds: done.seconds,
      summary: {
        total: done.summary.classified,
        polarity: done.summary.polarity,
        emotions: done.summary.emotions,
        intensity: done.summary.intensity,
        legalFlags: done.summary.legal_flags,
      },
    })) as number

    // 이전 스냅샷 항목 정리 (법적 검토 항목은 유지)
    await database.items.where('siteId').equals(siteId).and((r) => r.flagged === 0).delete()
    // 같은 댓글이 이번에 다시 플래그되면 예전 기록은 새 기록으로 바꾼다
    const newFlagged = new Set(
      items.filter((i) => i.classification?.legal_flag).map((i) => i.external_id),
    )
    await database.items
      .where('[siteId+flagged]')
      .equals([siteId, 1])
      .and((r) => newFlagged.has(r.externalId))
      .delete()

    const urls = new Map(before.map((r) => [r.externalId, r.url])) // 댓글 링크는 처음 읽을 때의 것을 지킨다
    const rows = items.map((i) => toRow(rejudge ? { ...i, url: urls.get(i.external_id) ?? null } : i, siteId, snapshotId))
    // 한도로 일부만 판정했으면 나머지 글은 '미분류'로 남긴다 (붙여넣은 글은 다시 읽을 곳이 없다)
    const got = new Set(items.map((i) => i.external_id))
    for (const { id: _id, ...r } of before) {
      if (!got.has(r.externalId)) rows.push({ ...r, snapshotId, polarity: null, classification: null, flagged: 0 })
    }
    await database.items.bulkAdd(rows)
    return siteId
  })
}

/** 가장 최근 분석의 글. 법적 검토로 남겨 둔 이전 글은 들어가지 않는다 */
export async function latestItems(database: SentinelDB, siteId: number): Promise<ItemRow[]> {
  const snapshots = await database.snapshots.where('siteId').equals(siteId).sortBy('analyzedAt')
  const latest = snapshots.at(-1)
  return latest ? database.items.where('snapshotId').equals(latest.id!).toArray() : []
}

/** 이 링크에서 이미 분석을 마친 붙여넣은 댓글의 ID */
export async function pastedIds(database: SentinelDB, url: string): Promise<Set<string>> {
  const site = await database.sites.where('url').equals(url).first()
  if (!site?.manual) return new Set()
  const rows = await database.items.where('siteId').equals(site.id!).toArray()
  return new Set(rows.filter((r) => r.classification).map((r) => r.externalId))
}

/** 붙여넣은 댓글을 앞 결과에 더한다. 요약은 지금까지 모은 댓글 전체로 다시 센다. */
export async function appendPasted(
  database: SentinelDB,
  meta: AnalyzeMeta,
  items: AnalyzeItem[],
  done: AnalyzeDone,
): Promise<number> {
  return database.transaction('rw', database.sites, database.snapshots, database.items, async () => {
    const existing = await database.sites.where('url').equals(meta.url).first()
    const siteKind = meta.kind === 'post' ? 'board' : 'post'
    const siteId: number =
      existing?.id ??
      ((await database.sites.add({
        url: meta.url,
        platform: meta.platform,
        title: meta.post.title,
        kind: siteKind,
        createdAt: done.analyzed_at,
        lastAnalyzedAt: null,
      })) as number)
    await database.sites.update(siteId, {
      title: meta.post.title ?? existing?.title ?? null,
      lastAnalyzedAt: done.analyzed_at,
      kind: siteKind,
      manual: true,
    })

    const incoming = new Set(items.map((i) => i.external_id))
    const latest = await latestItems(database, siteId)
    const kept = latest.filter((r) => !incoming.has(r.externalId))
    const rows = [...kept.map((r) => ({ ...r, id: undefined })), ...items.map((i) => toRow(i, siteId, 0))]
    const summary = summarize(rows.map((r) => ({ classification: r.classification, deleted: false })))
    const snapshotId = (await database.snapshots.add({
      siteId,
      analyzedAt: done.analyzed_at,
      total: summary.total,
      limitReached: false,
      stopped: done.stopped,
      model: meta.model,
      promptVersion: meta.prompt_version,
      summary,
      // 앞 결과에 더한 것이면 한 AI 의 성적으로 볼 수 없어 남기지 않는다
      ...(kept.length ? {} : { models: done.models, seconds: done.seconds }),
    })) as number
    await database.items.bulkDelete(latest.map((r) => r.id!))
    await database.items.bulkAdd(
      rows.map(({ id: _id, ...r }) => ({ ...r, snapshotId })),
    )
    return siteId
  })
}

/** 사이트와 그 스냅샷·항목을 모두 지운다 */
export async function deleteSite(database: SentinelDB, siteId: number): Promise<void> {
  await database.transaction('rw', database.sites, database.snapshots, database.items, async () => {
    await database.items.where('siteId').equals(siteId).delete()
    await database.snapshots.where('siteId').equals(siteId).delete()
    await database.sites.delete(siteId)
  })
}
