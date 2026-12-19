// 긍정·중립·부정 비율 막대 (100% 누적). 칸 사이 2px 간격, 충분히 넓은 칸에는 비율을 직접 표시.
import { useChartTheme } from '../app/theme'
import { fmtNum, fmtPct } from '../app/format'
import { POLARITIES, type Polarity } from '../types'

interface Props {
  polarity: Record<Polarity, number>
  compact?: boolean
}

export function PolarityBar({ polarity, compact }: Props) {
  const t = useChartTheme()
  const total = POLARITIES.reduce((s, p) => s + polarity[p], 0)
  if (!total) return <div className={`pbar empty ${compact ? 'compact' : ''}`} />
  return (
    <div
      className={`pbar ${compact ? 'compact' : ''}`}
      role="img"
      aria-label={POLARITIES.map((p) => `${p} ${fmtPct(polarity[p] / total)}`).join(', ')}
    >
      {POLARITIES.filter((p) => polarity[p] > 0).map((p) => {
        const ratio = polarity[p] / total
        return (
          <div
            key={p}
            className="pbar-seg"
            style={{ flexGrow: polarity[p], background: t.polarity[p] }}
            title={`${p} ${fmtNum(polarity[p])}건 (${fmtPct(ratio, 1)})`}
          >
            {!compact && ratio >= 0.08 && (
              <span className={p === '중립' ? 'on-neutral' : 'on-color'}>
                {p} {fmtPct(ratio)}
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}
