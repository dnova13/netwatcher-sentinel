import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, apiJson } from '../api/http'
import { useApp } from '../app/context'
import { fmtDateTime, fmtNum, platformLabel } from '../app/format'
import { useAnalyze } from '../app/useAnalyze'
import { PolarityLegend } from '../components/Legend'
import { PolarityBar } from '../components/PolarityBar'
import { ProgressBar } from '../components/ProgressBar'
import type { Site } from '../types'

export function Home() {
  const { config, source } = useApp()
  const sites = useQuery({
    queryKey: ['sites'],
    queryFn: () => source.listSites(),
    refetchInterval: config.storage_mode === 'db' ? 30_000 : false,
  })
  return (
    <>
      <AddLink />
      <section>
        <div className="section-head">
          <h2>사이트별 분석</h2>
          {!!sites.data?.length && <PolarityLegend />}
        </div>
        {sites.isPending && <p className="muted">불러오는 중…</p>}
        {sites.error && <p className="error">{String(sites.error.message)}</p>}
        {sites.data?.length === 0 && (
          <p className="muted empty">
            아직 분석한 링크가 없습니다. 위에 유튜브 영상, 루리웹 게시판·글, DC 갤러리 목록 링크를 넣어 보세요.
          </p>
        )}
        <div className="site-grid">
          {sites.data?.map((s) => <SiteCard key={s.id} site={s} />)}
        </div>
      </section>
    </>
  )
}

function SiteCard({ site }: { site: Site }) {
  return (
    <Link to={`/sites/${site.id}`} className="card site-card">
      <div className="site-meta small muted">
        {platformLabel(site.platform)} · {site.kind === 'board' ? '게시판 글' : '댓글'}
        {!site.active && ' · 감시 꺼짐'}
      </div>
      <h3 className="site-title">{site.title ?? site.url}</h3>
      <PolarityBar polarity={site.polarity} compact />
      <div className="site-foot small">
        <span>
          {fmtNum(site.classified)}건 분석
          {site.total > site.classified && <span className="muted"> / {fmtNum(site.total)}건 수집</span>}
        </span>
        <span className="muted">{fmtDateTime(site.lastAnalyzedAt)}</span>
      </div>
      {site.lastError && <p className="error small">{site.lastError}</p>}
    </Link>
  )
}

function AddLink() {
  const { config } = useApp()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const analyze = useAnalyze()
  const [url, setUrl] = useState('')
  const [msg, setMsg] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const isLocal = config.storage_mode === 'local'

  async function submit(e: FormEvent) {
    e.preventDefault()
    setMsg(null)
    if (isLocal) {
      const result = await analyze.start(url.trim())
      if (result) navigate(`/sites/${result.siteId}`)
      return
    }
    setBusy(true)
    try {
      const t = await apiJson<{ id: number; collect_queued: boolean }>('/targets', {
        method: 'POST',
        body: JSON.stringify({ url: url.trim() }),
      })
      setUrl('')
      setMsg({
        kind: 'ok',
        text: t.collect_queued
          ? '등록했습니다. 곧 수집과 분류가 시작됩니다.'
          : '등록했습니다. 작업 큐에 넣지 못했으니 잠시 후 사이트 화면에서 [지금 수집]을 누르세요.',
      })
      await qc.invalidateQueries({ queryKey: ['sites'] })
    } catch (err) {
      setMsg({ kind: 'error', text: err instanceof ApiError ? err.message : '서버에 연결할 수 없습니다.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card add-link">
      <form onSubmit={submit} className="add-form">
        <input
          type="url"
          placeholder="유튜브 영상, 루리웹 게시판·글, DC 갤러리 목록 링크"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          required
          disabled={analyze.running || busy}
          aria-label="분석할 링크"
        />
        <button type="submit" className="primary" disabled={analyze.running || busy}>
          {isLocal ? '분석' : '등록'}
        </button>
      </form>
      <p className="muted small">
        최신 {fmtNum(config.max_items_per_analysis)}건까지 분석합니다. 영상·글 링크는 댓글을, 게시판 링크는 글
        {config.board_include_body ? '(제목과 본문)' : '(제목만)'}을 봅니다.
        {isLocal ? ' 결과는 이 브라우저에만 저장됩니다.' : ' 등록하면 주기적으로 다시 수집합니다.'}
      </p>
      <p className="muted small">
        네이버·다음 뉴스, 에펨코리아는 사이트가 robots.txt 로 자동 수집을 막고 있어 지원하지 않습니다. DC 는 글 댓글을
        내부 API 로만 보여줘서 갤러리 목록(글 제목)만 분석합니다.
      </p>
      {analyze.progress && <ProgressBar progress={analyze.progress} onCancel={analyze.cancel} />}
      {analyze.error && <p className="error" role="alert">{analyze.error}</p>}
      {analyze.notice && <p className="notice">{analyze.notice}</p>}
      {msg && <p className={msg.kind === 'ok' ? 'notice' : 'error'}>{msg.text}</p>}
    </section>
  )
}
