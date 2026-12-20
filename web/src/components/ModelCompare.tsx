// 분석할 때마다 어느 AI 가 판정했고 얼마나 걸렸는지 비교한다 (local 모드)
import { fmtNum, fmtPct, fmtShort, modelLabel } from '../app/format'
import { POLARITIES, type SnapshotPoint } from '../types'

const seconds = (s: number) => (s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : `${s.toFixed(1)}초`)

export function ModelCompare({ snapshots }: { snapshots: SnapshotPoint[] }) {
  const rows = snapshots.filter((s) => s.models).reverse()
  return (
    <section className="card">
      <header className="card-head">
        <div>
          <h3>AI 비교</h3>
          <p className="muted small">
            AI 를 바꾼 뒤 [같은 글로 다시 판정]을 누르면 한 줄씩 쌓입니다. 속도와 판정 차이를 보는
            표이며, 어느 AI 가 더 정확한지는 알 수 없습니다.
          </p>
        </div>
      </header>
      <div className="table-wrap">
        <table className="table compact">
          <thead>
            <tr>
              <th>판정한 AI</th>
              <th>시각</th>
              <th className="num">건수</th>
              <th className="num">판정 시간</th>
              {POLARITIES.map((p) => <th key={p} className="num">{p}</th>)}
              <th className="num">법적 검토</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => {
              const models = Object.entries(s.models!)
              return (
                <tr key={s.analyzedAt}>
                  <td>
                    {models.length === 0 && '판정하지 못함'}
                    {models.map(([m, n]) => (
                      <div key={m}>{modelLabel(m)}{models.length > 1 && <span className="muted"> {fmtNum(n)}건</span>}</div>
                    ))}
                    {s.stopped && <span className="flag">일부만 판정</span>}
                  </td>
                  <td>{fmtShort(s.analyzedAt)}</td>
                  <td className="num">{fmtNum(s.total)}</td>
                  <td className="num">{s.seconds === undefined ? '-' : seconds(s.seconds)}</td>
                  {POLARITIES.map((p) => (
                    <td key={p} className="num">{s.total ? fmtPct(s.polarity[p] / s.total) : '-'}</td>
                  ))}
                  <td className="num">{fmtNum(s.flagged)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
