// 화면에서 쓰는 공통 타입. db 모드(API)와 local 모드(IndexedDB)가 같은 모양으로 맞춘다.

export type Polarity = '긍정' | '부정' | '중립'
export const POLARITIES: Polarity[] = ['긍정', '중립', '부정']

export const POSITIVE_EMOTIONS = ['기쁨', '감동', '감사', '응원', '칭찬', '기대', '공감', '안도']
export const NEGATIVE_EMOTIONS = [
  '분노', '혐오', '실망', '슬픔', '불안', '불신', '조롱', '불만', '피로', '위협',
]

export type StorageMode = 'db' | 'local'

export interface AppConfig {
  storage_mode: StorageMode
  auth_required: boolean
  allow_signup: boolean
  max_items_per_analysis: number
  board_include_body: boolean
  /** false 면 서버가 사이트에 접속하지 않고 붙여넣은 댓글만 분석한다 */
  auto_collect: boolean
}

export interface Classification {
  polarity: Polarity
  primary: string | null
  emotions: string[]
  intensity: number
  legal_flag: string | null
  legal_reason: string | null
  confidence: number | null
}

/** 분석 항목 1건: 댓글(comment) 또는 게시판 글(post) */
export interface Item {
  key: string
  kind: 'comment' | 'post'
  body: string | null
  url: string | null
  postedAt: string | null
  deleted: boolean
  classification: Classification | null
}

/** 사이트 = 사용자가 넣은 링크 1개 (db: 감시 대상, local: 분석한 링크) */
export interface Site {
  id: string
  url: string
  platform: string
  title: string | null
  kind: 'post' | 'board'
  total: number
  classified: number
  polarity: Record<Polarity, number>
  lastAnalyzedAt: string | null
  lastError: string | null
  active: boolean
  /** 직접 붙여넣은 글: 서버가 수집하지 않으므로 수집·감시 버튼을 숨긴다 */
  manual?: boolean
}

export interface DailyCount {
  day: string
  긍정: number
  중립: number
  부정: number
}

export interface Summary {
  total: number
  polarity: Record<Polarity, number>
  emotions: Record<string, number>
  intensity: Record<string, number>
  legalFlags: Record<string, number>
}

export interface SnapshotPoint {
  analyzedAt: string
  total: number
  negativeRatio: number
  polarity: Record<Polarity, number>
  flagged: number
  /** 실제로 판정한 AI → 건수. 예전 기록에는 없다 */
  models?: Record<string, number>
  seconds?: number
  stopped: string | null
}

export interface Dashboard {
  site: Site
  summary: Summary
  daily: DailyCount[]
  /** local 모드: 분석할 때마다 쌓이는 스냅샷 추이 */
  snapshots: SnapshotPoint[]
  limitReached: boolean
}

/** 법적 검토 대상 (고소 가능성이 있는 심한 댓글·글) */
export interface Flagged {
  key: string
  siteId: string
  siteTitle: string | null
  siteUrl: string
  platform: string
  kind: 'comment' | 'post'
  body: string | null
  itemUrl: string | null
  author: string | null
  authorId: string | null
  postedAt: string | null
  collectedAt: string
  legalFlag: string
  legalReason: string | null
  confidence: number | null
  deleted: boolean
  /** db 모드: 법적 검토 대상으로 복사돼 검토·증거 확보 대상이 된 경우 */
  candidateId?: number | null
  reviewStatus?: ReviewStatus | null
  evidenceStatus?: EvidenceStatus | null
  evidenceError?: string | null
  evidenceCount?: number
}

export type ReviewStatus = 'new' | 'reviewing' | 'confirmed' | 'dismissed' | 'filed'
export type EvidenceStatus = 'pending' | 'capturing' | 'done' | 'partial' | 'failed' | 'skipped'

export interface EvidenceFile {
  id: number
  kind: string
  sha256: string
  size_bytes: number | null
  content_type: string | null
  filename: string | null
  tsa_status: string | null
  tsa_time: string | null
  captured_at: string | null
  created_at: string
  uploaded_by: number | null
  note: string | null
}

export interface Candidate {
  id: number
  target_id: number | null
  kind: 'comment' | 'post'
  platform: string | null
  flag: string
  reason: string | null
  judged_by: string | null
  body_snapshot: string
  body_hash: string
  author_display: string | null
  author_platform_id: string | null
  post_title: string | null
  post_url: string | null
  comment_url: string | null
  posted_at: string | null
  collected_at: string | null
  status: ReviewStatus
  reviewer_note: string | null
  evidence_status: EvidenceStatus
  evidence_error: string | null
  created_at: string
  updated_at: string | null
  files: EvidenceFile[]
}
