// db 모드: 서버 API 에서 읽는다 (로그인 사용자의 데이터만 돌아온다)
import { apiJson } from '../api/http'
import type { Dashboard, EvidenceStatus, Flagged, Item, Polarity, ReviewStatus, Site } from '../types'
import { itemLink } from './aggregate'
import type { DataSource } from './source'

interface TargetDTO {
  id: number
  kind: 'post' | 'board'
  url: string
  normalized_url: string
  adapter: string
  active: boolean
  last_polled_at: string | null
  last_error: string | null
}

interface PostDTO {
  id: number
  target_id: number
  platform: string
  url: string
  title: string | null
  comment_count: number
  classified_count: number
  polarity: Record<Polarity, number>
}

interface CommentDTO {
  id: number
  kind: 'comment' | 'post'
  url: string | null
  external_id: string
  body: string | null
  posted_at: string | null
  deleted_at: string | null
  classification: {
    polarity: Polarity
    primary_emotion: string | null
    emotions: string[]
    intensity: number
    legal_flag: string | null
    confidence: number | null
  } | null
}

interface StatsDTO {
  total: number
  polarity: Record<Polarity, number>
  emotions: Record<string, number>
  intensity: Record<string, number>
  legal_flags: Record<string, number>
  daily: { day: string; 긍정: number; 부정: number; 중립: number }[]
}

interface FlaggedDTO {
  id: number
  kind: 'comment' | 'post'
  url: string | null
  external_id: string
  body: string | null
  posted_at: string | null
  first_seen_at: string
  deleted_at: string | null
  target_id: number
  post_url: string
  post_title: string | null
  platform: string
  legal_flag: string
  legal_reason: string | null
  confidence: number | null
  author_display: string | null
  author_platform_id: string | null
  candidate_id: number | null
  review_status: ReviewStatus | null
  evidence_status: EvidenceStatus | null
  evidence_error: string | null
  evidence_count: number
}

const ZERO: Record<Polarity, number> = { 긍정: 0, 중립: 0, 부정: 0 }

function toSite(t: TargetDTO, post: PostDTO | undefined): Site {
  return {
    id: String(t.id),
    url: t.normalized_url,
    platform: post?.platform ?? t.adapter,
    title: post?.title ?? null,
    kind: t.kind,
    total: post?.comment_count ?? 0,
    classified: post?.classified_count ?? 0,
    polarity: post?.polarity ?? { ...ZERO },
    lastAnalyzedAt: t.last_polled_at,
    lastError: t.last_error,
    active: t.active,
    manual: t.adapter === 'manual',
  }
}

async function postsOf(targetId: string): Promise<PostDTO[]> {
  return apiJson<PostDTO[]>(`/posts?target=${encodeURIComponent(targetId)}&limit=200`)
}

export const dbSource: DataSource = {
  async listSites() {
    const [targets, posts] = await Promise.all([
      apiJson<TargetDTO[]>('/targets?limit=200'),
      apiJson<PostDTO[]>('/posts?limit=200'),
    ])
    const byTarget = new Map(posts.map((p) => [p.target_id, p]))
    return targets.map((t) => toSite(t, byTarget.get(t.id)))
  },

  async getDashboard(siteId) {
    const [target, posts, stats] = await Promise.all([
      apiJson<TargetDTO>(`/targets/${encodeURIComponent(siteId)}`),
      postsOf(siteId),
      apiJson<StatsDTO>(`/stats/sentiment?target=${encodeURIComponent(siteId)}`),
    ])
    const d: Dashboard = {
      site: toSite(target, posts[0]),
      summary: {
        total: stats.total,
        polarity: stats.polarity,
        emotions: stats.emotions,
        intensity: stats.intensity,
        legalFlags: stats.legal_flags,
      },
      daily: stats.daily,
      snapshots: [],
      limitReached: false,
    }
    return d
  },

  async listItems(siteId, polarity) {
    const posts = await postsOf(siteId)
    if (!posts.length) return []
    const q = new URLSearchParams({ limit: '1000' })
    if (polarity) q.set('polarity', polarity)
    const post = posts[0]
    const rows = await apiJson<CommentDTO[]>(`/posts/${post.id}/comments?${q}`)
    return rows.map(
      (c): Item => ({
        key: String(c.id),
        kind: c.kind,
        body: c.body,
        url: itemLink(post.platform, post.url, c.external_id, c.url),
        postedAt: c.posted_at,
        deleted: c.deleted_at !== null,
        classification: c.classification && {
          polarity: c.classification.polarity,
          primary: c.classification.primary_emotion,
          emotions: c.classification.emotions,
          intensity: c.classification.intensity,
          legal_flag: c.classification.legal_flag,
          legal_reason: null,
          confidence: c.classification.confidence,
        },
      }),
    )
  },

  async listFlagged(siteId) {
    const q = new URLSearchParams({ limit: '1000' })
    if (siteId) q.set('target', siteId)
    const rows = await apiJson<FlaggedDTO[]>(`/legal/flagged?${q}`)
    return rows.map(
      (r): Flagged => ({
        key: String(r.id),
        siteId: String(r.target_id),
        siteTitle: r.post_title,
        siteUrl: r.post_url,
        platform: r.platform,
        kind: r.kind,
        body: r.body,
        itemUrl: itemLink(r.platform, r.post_url, r.external_id, r.url),
        author: r.author_display,
        authorId: r.author_platform_id,
        postedAt: r.posted_at,
        collectedAt: r.first_seen_at,
        legalFlag: r.legal_flag,
        legalReason: r.legal_reason,
        confidence: r.confidence,
        deleted: r.deleted_at !== null,
        candidateId: r.candidate_id,
        reviewStatus: r.review_status,
        evidenceStatus: r.evidence_status,
        evidenceError: r.evidence_error,
        evidenceCount: r.evidence_count,
      }),
    )
  },
}
