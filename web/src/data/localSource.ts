// local 모드: 브라우저 IndexedDB 에서 읽는다
import type { ItemRow, SentinelDB, SiteRow, SnapshotRow } from '../local/db'
import type { Dashboard, Flagged, Item, Polarity, Site } from '../types'
import { linkOf } from '../local/paste'
import { dailyCounts, emptySummary, itemLink, negativeRatio } from './aggregate'
import type { DataSource } from './source'

function titleOf(s: SiteRow): string | null {
  return s.title ?? (linkOf(s.url) ? null : s.kind === 'board' ? '붙여넣은 게시글' : '붙여넣은 댓글')
}

function toSite(s: SiteRow, latest: SnapshotRow | undefined): Site {
  const summary = latest?.summary ?? emptySummary()
  return {
    id: String(s.id),
    url: s.url,
    platform: s.platform,
    title: titleOf(s),
    kind: s.kind,
    total: latest?.total ?? 0,
    classified: summary.total,
    polarity: summary.polarity,
    lastAnalyzedAt: s.lastAnalyzedAt,
    lastError: null,
    active: true,
    manual: s.manual,
  }
}

function toItem(r: ItemRow, site: SiteRow): Item {
  return {
    key: String(r.id),
    kind: r.kind,
    body: r.body,
    url: itemLink(site.platform, site.url, r.externalId, r.url),
    postedAt: r.postedAt,
    deleted: false,
    classification: r.classification,
  }
}

async function latestSnapshot(database: SentinelDB, siteId: number): Promise<SnapshotRow | undefined> {
  const rows = await database.snapshots.where('siteId').equals(siteId).sortBy('analyzedAt')
  return rows.at(-1)
}

async function getSite(database: SentinelDB, siteId: string): Promise<SiteRow> {
  const site = await database.sites.get(Number(siteId))
  if (!site) throw new Error('이 브라우저에 저장된 분석 결과가 없습니다.')
  return site
}

export function localSource(database: SentinelDB): DataSource {
  return {
    async listSites() {
      const sites = await database.sites.orderBy('lastAnalyzedAt').reverse().toArray()
      return Promise.all(sites.map(async (s) => toSite(s, await latestSnapshot(database, s.id!))))
    },

    async getDashboard(siteId) {
      const site = await getSite(database, siteId)
      const snapshots = await database.snapshots.where('siteId').equals(site.id!).sortBy('analyzedAt')
      const latest = snapshots.at(-1)
      // 차트는 최신 분석 결과 기준 (법적 검토로 남겨 둔 이전 항목은 빼고)
      const rows = latest
        ? await database.items.where('snapshotId').equals(latest.id!).toArray()
        : []
      const d: Dashboard = {
        site: toSite(site, latest),
        summary: latest?.summary ?? emptySummary(),
        daily: dailyCounts(rows.map((r) => toItem(r, site))),
        snapshots: snapshots.map((s) => ({
          analyzedAt: s.analyzedAt,
          total: s.total,
          negativeRatio: negativeRatio(s.summary.polarity),
          polarity: s.summary.polarity,
          flagged: Object.values(s.summary.legalFlags).reduce((a, b) => a + b, 0),
          models: s.models,
          seconds: s.seconds,
          stopped: s.stopped,
        })),
        limitReached: latest?.limitReached ?? false,
      }
      return d
    },

    async listItems(siteId, polarity?: Polarity) {
      const site = await getSite(database, siteId)
      const latest = await latestSnapshot(database, site.id!)
      if (!latest) return []
      let rows = await database.items.where('snapshotId').equals(latest.id!).toArray()
      if (polarity) rows = rows.filter((r) => r.polarity === polarity)
      rows.sort((a, b) => (b.postedAt ?? '').localeCompare(a.postedAt ?? ''))
      return rows.map((r) => toItem(r, site))
    },

    async listFlagged(siteId) {
      const sites = new Map((await database.sites.toArray()).map((s) => [s.id!, s]))
      const snapshots = new Map((await database.snapshots.toArray()).map((s) => [s.id!, s]))
      let rows = await database.items.where('flagged').equals(1).toArray()
      if (siteId) rows = rows.filter((r) => r.siteId === Number(siteId))
      const out = rows.flatMap((r): Flagged[] => {
        const site = sites.get(r.siteId)
        const c = r.classification
        if (!site || !c?.legal_flag) return []
        return [
          {
            key: String(r.id),
            siteId: String(r.siteId),
            siteTitle: titleOf(site),
            siteUrl: linkOf(site.url) ?? '',
            platform: site.platform,
            kind: r.kind,
            body: r.body,
            itemUrl: itemLink(site.platform, site.url, r.externalId, r.url),
            author: r.author,
            authorId: r.authorId,
            postedAt: r.postedAt,
            collectedAt: snapshots.get(r.snapshotId)?.analyzedAt ?? '',
            legalFlag: c.legal_flag,
            legalReason: c.legal_reason,
            confidence: c.confidence,
            deleted: false,
          },
        ]
      })
      return out.sort((a, b) => b.collectedAt.localeCompare(a.collectedAt))
    },
  }
}
