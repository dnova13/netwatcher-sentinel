// 직접 붙여넣기, 사이트 분석, 사람 검토, 모델 품질 API (db 모드 전용)
import type { Polarity } from '../types'
import { apiJson } from './http'

const post = <T>(path: string, body?: unknown) =>
  apiJson<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

export interface PasteItem {
  body: string
  author: string | null
  posted_at: string | null
  kind: 'comment' | 'post'
  legal_flag: string | null
}

export interface PasteResult {
  target_id: number
  added: number
  duplicated: number
  candidate_ids: number[]
}

export const paste = (body: { url: string; title: string | null; items: PasteItem[] }) =>
  post<PasteResult>('/manual', body)

export interface SiteProfile {
  id: number
  domain: string
  url: string
  status: 'analyzing' | 'draft' | 'verified' | 'rejected' | 'failed' | 'broken'
  fail_reason: string | null
  candidates: {
    count: number
    samples: { author: string | null; posted_at: string | null; body: string }[]
  }[]
}

export const analyzeSite = (url: string) => post<SiteProfile>('/sites', { url })
export const getSiteProfile = (id: number) => apiJson<SiteProfile>(`/sites/${id}`)
export const verifySite = (id: number, candidate: number | null) =>
  post<SiteProfile>(`/sites/${id}/verify`, { candidate })

export interface Label {
  polarity: Polarity
  primary: string | null
  emotions: string[]
  intensity: number
  legal_flag: string | null
}

export interface Vote {
  model: string
  mode: 'single' | 'parallel' | 'reverify'
  status: 'ok' | 'blocked' | 'error'
  polarity: Polarity | null
  primary: string | null
  intensity: number | null
  legal_flag: string | null
  legal_reason: string | null
  confidence: number | null
}

export interface ReviewItem {
  id: number
  reason: string
  body: string
  platform: string
  url: string | null
  post_title: string | null
  current: Label
  votes: Vote[]
}

export const getReviewQueue = () => apiJson<{ total: number; items: ReviewItem[] }>('/review/queue')
export const resolveReview = (id: number, label: Label) =>
  post<{ candidate_ids: number[] }>(`/review/${id}/resolve`, label)

export interface ModelRow {
  provider: string
  model: string
  calls: number
  items: number
  ok: number
  blocked: number
  error: number
  cost_usd: number
  latency_ms: number | null
  human_n: number
  human_same: number
  vote_n: number
  vote_same: number
}

export interface Quality {
  days: number
  models: ModelRow[]
  agreement: Record<string, number>
  budgets: { key: string; used: number; limit: number; unit: string }[]
}

export const getQuality = (days: number) => apiJson<Quality>(`/models/quality?days=${days}`)

export interface GoldStatus {
  total: number
  labeled: number
  models: { ref: string; paid: boolean }[]
}

export interface GoldItem {
  id: number
  platform: string
  context: string
  body: string
}

export const getGold = () => apiJson<GoldStatus>('/models/gold')
export const sampleGold = (count: number) => post<{ added: number }>('/models/gold/sample', { count })
export const nextGold = () => apiJson<GoldItem | null>('/models/gold/next')
export const labelGold = (id: number, label: Label) =>
  apiJson<void>(`/models/gold/${id}`, { method: 'PUT', body: JSON.stringify(label) })
export const removeGold = (id: number) => apiJson<void>(`/models/gold/${id}`, { method: 'DELETE' })

export interface EvalMetrics {
  answered: number
  polarity_accuracy: number | null
  confusion: Record<Polarity, Record<Polarity, number>>
  recall: Record<Polarity, number | null>
  primary_accuracy: number | null
  intensity_close: number | null
  legal_total: number
  legal_recall: number | null
  legal_precision: number | null
}

export interface Eval {
  id: number
  model: string
  prompt_version: string
  status: 'queued' | 'running' | 'done' | 'partial' | 'failed'
  total: number
  metrics: EvalMetrics | null
  error: string | null
  created_at: string
}

export const getEvals = () => apiJson<Eval[]>('/models/evals')
export const startEval = (model: string) => post<Eval>('/models/evals', { model })
