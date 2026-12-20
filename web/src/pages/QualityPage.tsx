import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  getEvals, getGold, getQuality, labelGold, nextGold, removeGold, sampleGold, startEval,
  type Eval, type Label,
} from '../api/stage6'
import { useApp } from '../app/context'
import { fmtDateTime, fmtNum, fmtPct, platformLabel } from '../app/format'
import { AGREEMENT_LABEL, EVAL_LABEL } from '../app/legalLabels'
import { LabelForm } from '../components/LabelForm'
import { POLARITIES } from '../types'

const pct = (v: number | null | undefined) => (v === null || v === undefined ? '-' : fmtPct(v, 1))
const ratio = (a: number, b: number) => (b ? `${fmtPct(a / b, 1)} (${fmtNum(b)}건)` : '-')

export function QualityPage() {
  const { config } = useApp()
  if (config.storage_mode !== 'db') {
    return <p className="notice">모델 품질은 서버 저장(db) 모드에서만 볼 수 있습니다.</p>
  }
  return (
    <>
      <div>
        <h2>모델 품질</h2>
        <p className="muted small">모델이 얼마나 정확한지, 하루 한도를 얼마나 썼는지 봅니다.</p>
      </div>
      <Usage />
      <Gold />
      <Evals />
    </>
  )
}

function Usage() {
  const [days, setDays] = useState(30)
  const q = useQuery({ queryKey: ['quality', days], queryFn: () => getQuality(days) })
  return (
    <section className="card">
      <header className="card-head">
        <h3>사용량과 일치율</h3>
        <div className="segmented" role="group" aria-label="기간">
          {[7, 30, 90].map((n) => (
            <button key={n} type="button" aria-pressed={days === n} onClick={() => setDays(n)}>{n}일</button>
          ))}
        </div>
      </header>
      {q.error && <p className="error">{q.error.message}</p>}
      {q.data && (
        <>
          {q.data.models.length === 0 ? (
            <p className="muted empty">이 기간에 분류한 글이 없습니다.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>모델</th><th className="num">호출</th><th className="num">판정한 글</th><th className="num">실패·거부</th>
                    <th className="num">평균 시간</th><th className="num">비용</th>
                    <th className="num">모델 합의와 일치</th><th className="num">사람 판정과 일치</th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.models.map((m) => (
                    <tr key={`${m.provider}:${m.model}`}>
                      <td>{m.model}<div className="muted small">{m.provider}</div></td>
                      <td className="num">{fmtNum(m.calls)}</td>
                      <td className="num">{fmtNum(m.ok)}</td>
                      <td className="num">{fmtNum(m.blocked + m.error)}</td>
                      <td className="num">{m.latency_ms === null ? '-' : `${(m.latency_ms / 1000).toFixed(1)}초`}</td>
                      <td className="num">{m.cost_usd ? `$${m.cost_usd.toFixed(3)}` : '-'}</td>
                      <td className="num">{ratio(m.vote_same, m.vote_n)}</td>
                      <td className="num">{ratio(m.human_same, m.human_n)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {Object.keys(q.data.agreement).length > 0 && (
            <p className="small muted">
              여러 모델 비교 결과: {Object.entries(AGREEMENT_LABEL).map(([k, v]) => `${v} ${fmtNum(q.data.agreement[k] ?? 0)}건`).join(' · ')}
            </p>
          )}
          <h4>오늘 쓴 한도</h4>
          <div className="budget-grid">
            {q.data.budgets.map((b) => (
              <label key={b.key} className="small">
                <span>{b.key} <span className="muted">{fmtNum(b.used)} / {fmtNum(b.limit)}{b.unit}</span></span>
                <meter min={0} max={b.limit || 1} high={(b.limit || 1) * 0.8} optimum={0} value={b.used} />
              </label>
            ))}
          </div>
          <p className="muted small">한도는 서버의 모든 사용자가 함께 쓰며, 한국 시간 오전 9시에 초기화됩니다.</p>
        </>
      )}
    </section>
  )
}

function Gold() {
  const qc = useQueryClient()
  const status = useQuery({ queryKey: ['gold'], queryFn: getGold })
  const item = useQuery({ queryKey: ['gold-next'], queryFn: nextGold, refetchOnWindowFocus: false })
  const refresh = () => Promise.all([
    qc.invalidateQueries({ queryKey: ['gold'] }),
    qc.invalidateQueries({ queryKey: ['gold-next'] }),
  ])
  const sample = useMutation({ mutationFn: () => sampleGold(200), onSuccess: refresh })
  const save = useMutation({ mutationFn: (l: Label) => labelGold(item.data!.id, l), onSuccess: refresh })
  const remove = useMutation({ mutationFn: () => removeGold(item.data!.id), onSuccess: refresh })
  const s = status.data
  const error = status.error ?? item.error ?? sample.error ?? save.error ?? remove.error
  return (
    <section className="card">
      <header className="card-head">
        <div>
          <h3>정답 붙이기{s && s.total > 0 ? ` ${fmtNum(s.labeled)} / ${fmtNum(s.total)}` : ''}</h3>
          <p className="muted small">
            모은 글에서 문장을 뽑아 직접 정답을 붙입니다. 이 정답으로 모델을 채점합니다. 200개쯤이면 비교하기에 충분합니다.
          </p>
        </div>
        <button type="button" disabled={sample.isPending} onClick={() => sample.mutate()}>문장 200개 뽑기</button>
      </header>
      {sample.data && (
        <p className="notice" role="status">
          {sample.data.added ? `${fmtNum(sample.data.added)}개를 뽑았습니다.` : '새로 뽑을 글이 없습니다. 먼저 글을 수집하고 분류하세요.'}
        </p>
      )}
      {error && <p className="error" role="alert">{error.message}</p>}
      {item.data ? (
        <div className="gold-item">
          <p className="small muted">{platformLabel(item.data.platform)}{item.data.context && ` · ${item.data.context}`}</p>
          <p className="review-body">{item.data.body}</p>
          <LabelForm
            key={item.data.id}
            submitLabel="정답 저장"
            busy={save.isPending || remove.isPending || item.isFetching}
            onSubmit={(l) => save.mutate(l)}
            extra={
              <button type="button" disabled={save.isPending || remove.isPending || item.isFetching} onClick={() => remove.mutate()}>
                판단하기 어려움 (빼기)
              </button>
            }
          />
        </div>
      ) : (
        s && s.total > 0 && <p className="muted empty">뽑은 문장에 모두 정답을 붙였습니다.</p>
      )}
    </section>
  )
}

function Evals() {
  const qc = useQueryClient()
  const gold = useQuery({ queryKey: ['gold'], queryFn: getGold })
  const evals = useQuery({
    queryKey: ['evals'],
    queryFn: getEvals,
    refetchInterval: (q) => (q.state.data?.some((e) => e.status === 'queued' || e.status === 'running') ? 3000 : false),
  })
  const [picked, setPicked] = useState('')
  const models = gold.data?.models ?? []
  const model = picked || models[0]?.ref || ''
  const paid = models.find((m) => m.ref === model)?.paid
  const start = useMutation({
    mutationFn: () => startEval(model),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['evals'] }),
  })
  return (
    <section className="card">
      <h3>모델 채점</h3>
      {gold.data && models.length === 0 ? (
        <p className="muted">쓸 수 있는 모델이 없습니다. 관리자 페이지나 .env 파일에 API 키를 넣으세요.</p>
      ) : (
        <div className="actions eval-form">
          <select aria-label="채점할 모델" value={model} onChange={(e) => setPicked(e.target.value)}>
            {models.map((m) => <option key={m.ref} value={m.ref}>{m.ref}{m.paid ? ' (유료)' : ''}</option>)}
          </select>
          <button type="button" className="primary" disabled={!gold.data?.labeled || start.isPending} onClick={() => start.mutate()}>채점 시작</button>
          {!gold.data?.labeled && <span className="muted small">먼저 정답을 붙이세요.</span>}
        </div>
      )}
      <p className="muted small">
        채점도 하루 호출 한도를 씁니다.{paid && ' 이 모델은 유료이며 하루 비용 상한 안에서만 호출합니다.'}
      </p>
      {(start.error ?? evals.error) && <p className="error" role="alert">{(start.error ?? evals.error)?.message}</p>}
      {evals.data?.map((e) => <EvalCard key={e.id} e={e} />)}
    </section>
  )
}

function EvalCard({ e }: { e: Eval }) {
  const m = e.metrics
  return (
    <details className="eval">
      <summary>
        <strong>{e.model}</strong>{' '}
        <span className="muted small">{fmtDateTime(e.created_at)} · {EVAL_LABEL[e.status]}</span>
        {m && <span className="small"> · 감정 정확도 {pct(m.polarity_accuracy)} · 법적 문제 찾은 비율 {pct(m.legal_recall)}</span>}
      </summary>
      {e.error && <p className="error small">{e.error}</p>}
      {m && (
        <div className="grid-2">
          <dl className="facts">
            <dt>채점한 문장</dt><dd>{fmtNum(m.answered)} / {fmtNum(e.total)} (프롬프트 {e.prompt_version})</dd>
            <dt>감정(긍정·중립·부정) 정확도</dt><dd>{pct(m.polarity_accuracy)}</dd>
            <dt>대표 감정 정확도</dt><dd>{pct(m.primary_accuracy)}</dd>
            <dt>강도 차이 1 이하</dt><dd>{pct(m.intensity_close)}</dd>
            <dt>법적 문제를 찾은 비율</dt><dd>{pct(m.legal_recall)} (정답 {fmtNum(m.legal_total)}건)</dd>
            <dt>법적 표시가 맞은 비율</dt><dd>{pct(m.legal_precision)}</dd>
          </dl>
          <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>정답 \ 모델</th>{POLARITIES.map((p) => <th key={p} className="num">{p}</th>)}<th className="num">맞힌 비율</th></tr></thead>
              <tbody>
                {POLARITIES.map((g) => (
                  <tr key={g}>
                    <th scope="row">{g}</th>
                    {POLARITIES.map((p) => <td key={p} className={g === p ? 'num hit' : 'num'}>{fmtNum(m.confusion[g][p])}</td>)}
                    <td className="num">{pct(m.recall[g])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </details>
  )
}
