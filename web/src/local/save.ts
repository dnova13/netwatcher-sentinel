// 분석 1회 결과를 IndexedDB 에 저장한다.
import type { Classification, Summary } from '../types'
import type { ItemRow, SentinelDB } from './db'

/** 서버 SSE 의 meta 이벤트 */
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

/** 서버 SSE 의 items 이벤트 원소 */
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

/** 서버 SSE 의 done 이벤트 */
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
  analyzed_at: string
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
    await database.sites.update(siteId, { title: meta.post.title, lastAnalyzedAt: done.analyzed_at })

    const snapshotId = (await database.snapshots.add({
      siteId,
      analyzedAt: done.analyzed_at,
      total: done.summary.classified,
      limitReached: done.limit_reached,
      stopped: done.stopped,
      model: meta.model,
      promptVersion: meta.prompt_version,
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

    const rows: ItemRow[] = items.map((i) => ({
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
    }))
    await database.items.bulkAdd(rows)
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
