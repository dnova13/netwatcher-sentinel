// local 모드 저장소: 브라우저 IndexedDB (PC·브라우저별로 따로 저장되고 서버에는 남지 않는다)
import Dexie, { type EntityTable } from 'dexie'
import type { Classification, Polarity, Summary } from '../types'

export interface SiteRow {
  id?: number
  url: string // 정규화된 링크 (같은 링크는 한 사이트)
  platform: string
  title: string | null
  kind: 'post' | 'board'
  createdAt: string
  lastAnalyzedAt: string | null
}

export interface SnapshotRow {
  id?: number
  siteId: number
  analyzedAt: string
  total: number
  limitReached: boolean
  stopped: string | null // null | budget | rate_limited
  model: string
  promptVersion: string
  summary: Summary
}

export interface ItemRow {
  id?: number
  siteId: number
  snapshotId: number
  externalId: string
  kind: 'comment' | 'post'
  body: string | null
  url: string | null
  postedAt: string | null
  polarity: Polarity | null
  classification: Classification | null
  flagged: 0 | 1 // 법적 플래그 여부 (IndexedDB 는 boolean 색인이 안 되어 숫자로)
  author: string | null // 법적 플래그 항목만 서버가 내려준다
  authorId: string | null
}

export class SentinelDB extends Dexie {
  sites!: EntityTable<SiteRow, 'id'>
  snapshots!: EntityTable<SnapshotRow, 'id'>
  items!: EntityTable<ItemRow, 'id'>

  constructor(name = 'netwatcher-sentinel') {
    super(name)
    this.version(1).stores({
      sites: '++id, &url, lastAnalyzedAt',
      snapshots: '++id, siteId, analyzedAt',
      items: '++id, siteId, snapshotId, flagged, [siteId+flagged]',
    })
  }
}

export const db = new SentinelDB()
