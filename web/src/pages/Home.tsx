import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, apiJson } from '../api/http'
import { useApp } from '../app/context'
import { fmtDateTime, fmtNum, platformLabel } from '../app/format'
import { LocalAnalyze } from '../components/LocalAnalyze'
import { PolarityLegend } from '../components/Legend'
import { PolarityBar } from '../components/PolarityBar'
import { SiteLearn } from '../components/SiteLearn'
import type { Site } from '../types'

/** 첫 화면. local 모드는 입력만 두고, 분석한 목록은 '분석' 탭에 있다. */
export function Home() {
  const { config } = useApp()
  if (config.storage_mode === 'local') return <LocalAnalyze />
  return (
    <>
      {config.auto_collect ? (
        <AddLink />
      ) : (
        <p className="notice">
          자동 수집을 꺼 두었습니다. 댓글을 복사해 <Link to="/paste">직접 붙여넣기</Link>에서 넣어 주세요.
        </p>
      )}
      <SiteList />
    </>
  )
}

export function SiteList() {
  const { config, source } = useApp()
  const sites = useQuery({
    queryKey: ['sites'],
    queryFn: () => source.listSites(),
    refetchInterval: config.storage_mode === 'db' ? 30_000 : false,
  })
  return (
    <>
      {sites.error && <p className="error">{String(sites.error.message)}</p>}
      {/* 분석한 것이 없으면 제목까지 보이지 않는다 */}
      {sites.data?.length === 0 && <p className="muted empty">아직 분석한 글이 없습니다.</p>}
      {!!sites.data?.length && (
        <section>
          <div className="section-head">
            <h2>사이트별 분석</h2>
            <PolarityLegend />
          </div>
          <div className="site-grid">
            {sites.data.map((s) => <SiteCard key={s.id} site={s} />)}
          </div>
        </section>
      )}
    </>
  )
}

function SiteCard({ site }: { site: Site }) {
  return (
    <Link to={`/sites/${site.id}`} className="card site-card">
      <div className="site-meta small muted">
        {platformLabel(site.platform)} · {site.kind === 'board' ? '게시판 글' : '댓글'}
        {site.manual ? ' · 직접 붙여넣음' : !site.active && ' · 감시 꺼짐'}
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
  const qc = useQueryClient()
  const [url, setUrl] = useState('')
  const [msg, setMsg] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [learnUrl, setLearnUrl] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    await register(url.trim())
  }

  async function register(link: string) {
    setMsg(null)
    setLearnUrl(null)
    setBusy(true)
    try {
      const t = await apiJson<{ id: number; collect_queued: boolean }>('/targets', {
        method: 'POST',
        body: JSON.stringify({ url: link }),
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
      if (err instanceof ApiError && err.code === 'NEEDS_ANALYSIS') {
        setLearnUrl(link)
        return
      }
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
          placeholder="유튜브, 루리웹 또는 댓글이 있는 다른 사이트의 글 링크"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          required
          disabled={busy}
          aria-label="분석할 링크"
        />
        <button type="submit" className="primary" disabled={busy}>
          등록
        </button>
      </form>
      <p className="muted small">
        최신 {fmtNum(config.max_items_per_analysis)}건까지 분석합니다. 영상·글 링크는 댓글을, 게시판 링크는 글
        {config.board_include_body ? '(제목과 본문)' : '(제목만)'}을 봅니다.
        {' '}등록하면 1시간 이상 간격으로 다시 수집합니다. DC 는 등록할 수 없습니다.
      </p>
      <p className="muted small">
        네이버·다음 뉴스, 에펨코리아는 사이트가 자동 수집을 막고 있어 지원하지 않습니다.{' '}
        <Link to="/paste">직접 붙여넣기</Link>를 이용하세요.
      </p>
      {learnUrl && (
        <SiteLearn
          key={learnUrl}
          url={learnUrl}
          onReady={() => void register(learnUrl)}
          onClose={() => setLearnUrl(null)}
        />
      )}
      {msg && <p className={msg.kind === 'ok' ? 'notice' : 'error'}>{msg.text}</p>}
    </section>
  )
}
