import { useChartTheme } from '../app/theme'
import { POLARITIES } from '../types'

export function PolarityLegend() {
  const t = useChartTheme()
  return (
    <ul className="legend" aria-label="범례">
      {POLARITIES.map((p) => (
        <li key={p}>
          <span className="swatch" style={{ background: t.polarity[p] }} />
          {p}
        </li>
      ))}
    </ul>
  )
}
