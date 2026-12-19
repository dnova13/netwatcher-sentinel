import { fmtDateTime } from '../app/format'
import { useChartTheme } from '../app/theme'
import type { Item } from '../types'

export function ItemsTable({ items }: { items: Item[] }) {
  const t = useChartTheme()
  if (!items.length) return <p className="muted empty">해당하는 항목이 없습니다.</p>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th style={{ width: '50%' }}>내용</th>
            <th>감정</th>
            <th className="num">강도</th>
            <th>법적 플래그</th>
            <th>작성 시각</th>
          </tr>
        </thead>
        <tbody>
          {items.map((it) => {
            const c = it.classification
            return (
              <tr key={it.key} className={it.deleted ? 'deleted' : undefined}>
                <td className="body-cell">
                  {it.kind === 'post' && <span className="tag">글</span>}
                  {it.deleted && <span className="tag">삭제됨</span>}
                  {it.url ? (
                    <a href={it.url} target="_blank" rel="noreferrer noopener">{it.body ?? '(본문 없음)'}</a>
                  ) : (
                    (it.body ?? '(본문 없음)')
                  )}
                </td>
                <td>
                  {c ? (
                    <span className="pol">
                      <span className="swatch" style={{ background: t.polarity[c.polarity] }} />
                      {c.polarity}
                      {c.emotions.length > 0 && <span className="muted"> · {c.emotions.join(', ')}</span>}
                    </span>
                  ) : (
                    <span className="muted">미분류</span>
                  )}
                </td>
                <td className="num">{c?.intensity ?? '-'}</td>
                <td>{c?.legal_flag ? <span className="flag">{c.legal_flag}</span> : ''}</td>
                <td className="nowrap">{fmtDateTime(it.postedAt)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
