import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError, apiJson } from '../api/http'
import { useApp } from '../app/context'
import { fmtDateTime, fmtNum, fmtPct, platformLabel } from '../app/format'
import { useAnalyze } from '../app/useAnalyze'
import { negativeRatio, sortedEntries } from '../data/aggregate'
import { linkOf } from '../local/paste'
import { ModelCompare } from '../components/ModelCompare'
import { ChartCard } from '../components/ChartCard'
import { CountTable, DailyChart, DailyTable, EmotionChart, SnapshotChart, SnapshotTable } from '../components/charts'
import { FlaggedTable } from '../components/FlaggedTable'
import { ItemsTable } from '../components/ItemsTable'
import { LinkFailureNote } from '../components/LinkFailureNote'
import { PolarityLegend } from '../components/Legend'
import { PolarityBar } from '../components/PolarityBar'
import { StatTile } from '../components/StatTile'
import { db } from '../local/db'
import { deleteSite } from '../local/save'
import { POLARITIES, type Dashboard, type Polarity } from '../types'

export function SitePage() {
  const { id = '' } = useParams()
  const { config, source } = useApp()
  const dash = useQuery({
    queryKey: ['dashboard', id],
    queryFn: () => source.getDashboard(id),
    refetchInterval: config.storage_mode === 'db' ? 30_000 : false,
  })
  if (dash.isPending) return <p className="muted">불러오는 중…</p>
  if (dash.error) {
    return (
      <div>
        <p className="error">{dash.error.message}</p>
        <Link to="/sites">← 목록으로</Link>
      </div>
    )
  }
  return <SiteView d={dash.data} />
}

function SiteView({ d }: { d: Dashboard }) {
  const { config, source } = useApp()
  const { site, summary } = d
  const flaggedCount = Object.values(summary.legalFlags).reduce((a, b) => a + b, 0)
  const strong = summary.intensity['3'] ?? 0
  const flagged = useQuery({
    queryKey: ['flagged', site.id],
    queryFn: () => source.listFlagged(site.id),
  })

  return (
    <>
      <SiteHeader d={d} />

      <div className="tiles">
        <StatTile
          label="분석 건수"
          value={fmtNum(summary.total)}
          note={d.limitReached ? `최신 ${fmtNum(config.max_items_per_analysis)}건까지만 분석` : undefined}
        />
        <StatTile label="부정 비율" value={summary.total ? fmtPct(negativeRatio(summary.polarity)) : '-'} />
        <StatTile
          label="강한 표현 (강도 3)"
          value={summary.total ? fmtPct(strong / summary.total) : '-'}
          note={`${fmtNum(strong)}건 · 욕설, 격앙, 과장`}
        />
        <StatTile
          label={config.storage_mode === 'local' && !site.manual ? '법적 검토 (이번 분석)' : '법적 검토'}
          value={fmtNum(flaggedCount)}
          note={flaggedCount ? sortedEntries(summary.legalFlags).map(([k, v]) => `${k} ${v}`).join(' · ') : '없음'}
          tone={flaggedCount ? 'alert' : 'default'}
        />
      </div>

      <ChartCard
        title="감정 비율"
        empty={!summary.total}
        table={<CountTable label="감정" rows={POLARITIES.map((p) => [p, summary.polarity[p]])} />}
      >
        <PolarityBar polarity={summary.polarity} />
        <PolarityLegend />
      </ChartCard>

      <div className="grid-2">
        <ChartCard
          title="날짜별 감정"
          subtitle="작성일(한국 시간) 기준 건수"
          empty={!d.daily.length}
          table={<DailyTable data={d.daily} />}
        >
          <DailyChart data={d.daily} />
          <PolarityLegend />
        </ChartCard>
        <ChartCard
          title="세부 감정"
          subtitle="한 항목에 여러 감정이 붙을 수 있음 · 파랑 긍정, 빨강 부정"
          empty={!Object.keys(summary.emotions).length}
          table={<CountTable label="감정" rows={sortedEntries(summary.emotions)} />}
        >
          <EmotionChart emotions={summary.emotions} />
        </ChartCard>
      </div>

      {d.snapshots.some((s) => s.models) && <ModelCompare snapshots={d.snapshots} />}

      {config.storage_mode === 'local' && !site.manual && d.snapshots.length > 1 && (
        <ChartCard
          title="분석할 때마다의 부정 비율"
          subtitle={`이 브라우저에서 ${d.snapshots.length}번 분석`}
          table={<SnapshotTable data={d.snapshots} />}
        >
          <SnapshotChart data={d.snapshots} />
        </ChartCard>
      )}

      <section className="card">
        <header className="card-head">
          <div>
            <h3>법적 검토{flagged.data ? ` ${fmtNum(flagged.data.length)}건` : ''}</h3>
            <p className="muted small">
              법적 문제가 될 수 있는 심한 표현 (모델 판정 · 사람 확인 필요)
              {config.storage_mode === 'local' && ' · 이전 분석에서 찾은 후보도 지우지 않고 남겨 둔다'}
            </p>
          </div>
          <Link to="/legal" className="link-button">전체 목록</Link>
        </header>
        {flagged.data ? <FlaggedTable rows={flagged.data} showSite={false} /> : <p className="muted">불러오는 중…</p>}
      </section>

      <ItemsSection siteId={site.id} kindLabel={site.kind === 'board' ? '글' : '댓글'} />
    </>
  )
}

function SiteHeader({ d }: { d: Dashboard }) {
  const { config } = useApp()
  const { site } = d
  const navigate = useNavigate()
  const qc = useQueryClient()
  const analyze = useAnalyze()
  const [msg, setMsg] = useState<string | null>(null)
  const isLocal = config.storage_mode === 'local'

  async function pollNow() {
    try {
      await apiJson(`/targets/${site.id}/poll`, { method: 'POST' })
      setMsg('수집을 요청했습니다. 잠시 후 갱신됩니다.')
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : '요청이 실패했습니다.')
    }
  }

  async function toggleActive() {
    await apiJson(`/targets/${site.id}`, { method: 'PATCH', body: JSON.stringify({ active: !site.active }) })
    await qc.invalidateQueries()
  }

  async function remove() {
    if (!window.confirm('이 링크의 분석 결과와 법적 검토 글을 이 브라우저에서 모두 지웁니다. 되돌릴 수 없습니다.')) return
    await deleteSite(db, Number(site.id))
    await qc.invalidateQueries()
    navigate('/sites')
  }

  return (
    <section className="site-header">
      <Link to="/sites" className="small">← 사이트 목록</Link>
      <div className="site-meta small muted">
        {platformLabel(site.platform)} · {site.kind === 'board' ? '게시판 글 분석' : '댓글 분석'} · 마지막 분석{' '}
        {fmtDateTime(site.lastAnalyzedAt)}
      </div>
      <h2>{site.title ?? site.url}</h2>
      {linkOf(site.url) && (
        <a href={site.url} target="_blank" rel="noreferrer noopener" className="small mono">{site.url}</a>
      )}
      <div className="actions">
        {isLocal ? (
          <>
            {site.manual ? (
              <Link to={`/?${new URLSearchParams({ url: site.url, title: site.title ?? '' })}`}>{site.kind === 'board' ? '게시글' : '댓글'} 더 붙여넣기</Link>
            ) : (
              <button type="button" className="primary" disabled={analyze.running} onClick={() => analyze.start(site.url)}>
                다시 분석
              </button>
            )}
            <button
              type="button"
              disabled={analyze.running}
              title="저장해 둔 같은 글을 지금 설정된 AI 로 다시 판정합니다"
              onClick={() => analyze.start({ rejudge: Number(site.id), url: site.url })}
            >
              같은 글로 다시 판정
            </button>
            <button type="button" disabled={analyze.running} onClick={remove}>삭제</button>
          </>
        ) : site.manual ? (
          <Link to="/paste">글 더 붙여넣기</Link>
        ) : (
          <>
            {config.auto_collect ? (
              <>
                <button type="button" className="primary" onClick={pollNow}>지금 수집</button>
                <button type="button" onClick={toggleActive}>{site.active ? '감시 끄기' : '감시 켜기'}</button>
              </>
            ) : (
              <span className="muted small">자동 수집 꺼짐</span>
            )}
          </>
        )}
      </div>
      {site.lastError && <p className="error small">최근 오류: {site.lastError}</p>}
      {analyze.failure && (
        <LinkFailureNote failure={analyze.failure}>
          <Link to={`/?${new URLSearchParams({ url: site.url, title: site.title ?? '' })}`}>붙여넣기로 분석</Link>
        </LinkFailureNote>
      )}
      {analyze.error && <p className="error" role="alert">{analyze.error}</p>}
      {analyze.notice && <p className="notice">{analyze.notice}</p>}
      {msg && <p className="notice">{msg}</p>}
    </section>
  )
}

function ItemsSection({ siteId, kindLabel }: { siteId: string; kindLabel: string }) {
  const { source } = useApp()
  const [polarity, setPolarity] = useState<Polarity | undefined>(undefined)
  const items = useQuery({
    queryKey: ['items', siteId, polarity],
    queryFn: () => source.listItems(siteId, polarity),
  })
  return (
    <section className="card">
      <header className="card-head">
        <h3>{kindLabel} 목록</h3>
        <div className="segmented" role="group" aria-label="감정으로 거르기">
          {([undefined, ...POLARITIES] as (Polarity | undefined)[]).map((p) => (
            <button
              key={p ?? 'all'}
              type="button"
              aria-pressed={polarity === p}
              onClick={() => setPolarity(p)}
            >
              {p ?? '전체'}
            </button>
          ))}
        </div>
      </header>
      {items.data ? <ItemsTable items={items.data} /> : <p className="muted">불러오는 중…</p>}
    </section>
  )
}
