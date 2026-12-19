// 대시보드 차트. 얇은 막대, 데이터 끝 4px 둥근 모서리, 칸 사이 2px 간격, 흐린 격자, 마우스 올리면 툴팁.
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipContentProps,
} from 'recharts'
import type { NameType, ValueType } from 'recharts/types/component/DefaultTooltipContent'
import { fmtDateTime, fmtDay, fmtNum, fmtPct, fmtShort } from '../app/format'
import { useChartTheme } from '../app/theme'
import { sortedEntries } from '../data/aggregate'
import { NEGATIVE_EMOTIONS, POLARITIES, type DailyCount, type SnapshotPoint } from '../types'

const AXIS_TICK = { fontSize: 12 }

function TooltipBox({ title, rows }: { title: string; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <div className="tooltip">
      <div className="tooltip-title">{title}</div>
      {rows.map((r) => (
        <div key={r.label} className="tooltip-row">
          {r.color && <span className="swatch" style={{ background: r.color }} />}
          <span>{r.label}</span>
          <strong>{r.value}</strong>
        </div>
      ))}
    </div>
  )
}

// ---- 날짜별 감정 (누적 막대) -------------------------------------------------------
export function DailyChart({ data }: { data: DailyCount[] }) {
  const t = useChartTheme()
  const top = POLARITIES[POLARITIES.length - 1]
  const content = ({ active, payload, label }: TooltipContentProps<ValueType, NameType>) => {
    if (!active || !payload?.length) return null
    const d = payload[0].payload as DailyCount
    const total = d.긍정 + d.중립 + d.부정
    return (
      <TooltipBox
        title={`${String(label)} · ${fmtNum(total)}건`}
        rows={[...POLARITIES].reverse().map((p) => ({
          label: p,
          value: `${fmtNum(d[p])} (${fmtPct(total ? d[p] / total : 0)})`,
          color: t.polarity[p],
        }))}
      />
    )
  }
  return (
    <div className="chart" style={{ height: 240 }}>
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke={t.grid} />
          <XAxis
            dataKey="day"
            tickFormatter={fmtDay}
            tick={{ ...AXIS_TICK, fill: t.inkSecondary }}
            axisLine={{ stroke: t.axis }}
            tickLine={false}
            minTickGap={16}
          />
          <YAxis
            allowDecimals={false}
            tick={{ ...AXIS_TICK, fill: t.inkSecondary }}
            axisLine={false}
            tickLine={false}
          />
          <Tooltip content={content} cursor={{ fill: t.grid, opacity: 0.5 }} />
          {POLARITIES.map((p) => (
            <Bar
              key={p}
              dataKey={p}
              stackId="s"
              fill={t.polarity[p]}
              stroke={t.surface}
              strokeWidth={1}
              radius={p === top ? [4, 4, 0, 0] : 0}
              maxBarSize={28}
              isAnimationActive={false}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

export function DailyTable({ data }: { data: DailyCount[] }) {
  return (
    <table className="table compact">
      <thead>
        <tr>
          <th>날짜</th>
          {POLARITIES.map((p) => (
            <th key={p} className="num">{p}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {data.map((d) => (
          <tr key={d.day}>
            <td>{d.day}</td>
            {POLARITIES.map((p) => (
              <td key={p} className="num">{fmtNum(d[p])}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// ---- 세부 감정 (가로 막대) ---------------------------------------------------------
export function EmotionChart({ emotions }: { emotions: Record<string, number> }) {
  const t = useChartTheme()
  const data = sortedEntries(emotions).map(([name, count]) => ({ name, count }))
  const color = (name: string) => (NEGATIVE_EMOTIONS.includes(name) ? t.polarity.부정 : t.polarity.긍정)
  const content = ({ active, payload }: TooltipContentProps<ValueType, NameType>) => {
    if (!active || !payload?.length) return null
    const d = payload[0].payload as { name: string; count: number }
    return (
      <TooltipBox
        title={d.name}
        rows={[{ label: NEGATIVE_EMOTIONS.includes(d.name) ? '부정 감정' : '긍정 감정', value: `${fmtNum(d.count)}건`, color: color(d.name) }]}
      />
    )
  }
  return (
    <div className="chart" style={{ height: Math.max(120, data.length * 26 + 24) }}>
      <ResponsiveContainer>
        <BarChart data={data} layout="vertical" margin={{ top: 0, right: 40, bottom: 0, left: 0 }}>
          <CartesianGrid horizontal={false} stroke={t.grid} />
          <XAxis type="number" hide allowDecimals={false} />
          <YAxis
            type="category"
            dataKey="name"
            width={48}
            tick={{ ...AXIS_TICK, fill: t.ink }}
            axisLine={{ stroke: t.axis }}
            tickLine={false}
          />
          <Tooltip content={content} cursor={{ fill: t.grid, opacity: 0.5 }} />
          <Bar
            dataKey="count"
            radius={[0, 4, 4, 0]}
            barSize={14}
            isAnimationActive={false}
            label={{ position: 'right', fill: t.inkSecondary, fontSize: 12 }}
          >
            {data.map((d) => (
              <Cell key={d.name} fill={color(d.name)} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

export function CountTable({ rows, label }: { rows: [string, number][]; label: string }) {
  return (
    <table className="table compact">
      <thead>
        <tr>
          <th>{label}</th>
          <th className="num">건수</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k}>
            <td>{k}</td>
            <td className="num">{fmtNum(v)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// ---- 분석 스냅샷 추이 (local 모드, 단일 선) ------------------------------------------
export function SnapshotChart({ data }: { data: SnapshotPoint[] }) {
  const t = useChartTheme()
  const content = ({ active, payload }: TooltipContentProps<ValueType, NameType>) => {
    if (!active || !payload?.length) return null
    const d = payload[0].payload as SnapshotPoint
    return (
      <TooltipBox
        title={fmtDateTime(d.analyzedAt)}
        rows={[
          { label: '부정 비율', value: fmtPct(d.negativeRatio, 1), color: t.polarity.부정 },
          { label: '분석 건수', value: `${fmtNum(d.total)}건` },
        ]}
      />
    )
  }
  return (
    <div className="chart" style={{ height: 200 }}>
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 12, right: 16, bottom: 0, left: -12 }}>
          <CartesianGrid vertical={false} stroke={t.grid} />
          <XAxis
            dataKey="analyzedAt"
            tickFormatter={fmtShort}
            tick={{ ...AXIS_TICK, fill: t.inkSecondary }}
            axisLine={{ stroke: t.axis }}
            tickLine={false}
            minTickGap={24}
          />
          <YAxis
            domain={[0, 1]}
            tickFormatter={(v: number) => fmtPct(v)}
            tick={{ ...AXIS_TICK, fill: t.inkSecondary }}
            axisLine={false}
            tickLine={false}
          />
          <Tooltip content={content} cursor={{ stroke: t.axis, strokeWidth: 1 }} />
          <Line
            dataKey="negativeRatio"
            stroke={t.polarity.부정}
            strokeWidth={2}
            dot={{ r: 4, fill: t.polarity.부정, stroke: t.surface, strokeWidth: 2 }}
            activeDot={{ r: 5, stroke: t.surface, strokeWidth: 2 }}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

export function SnapshotTable({ data }: { data: SnapshotPoint[] }) {
  return (
    <table className="table compact">
      <thead>
        <tr>
          <th>분석 시각</th>
          <th className="num">분석 건수</th>
          <th className="num">부정 비율</th>
        </tr>
      </thead>
      <tbody>
        {[...data].reverse().map((d) => (
          <tr key={d.analyzedAt}>
            <td>{fmtDateTime(d.analyzedAt)}</td>
            <td className="num">{fmtNum(d.total)}</td>
            <td className="num">{fmtPct(d.negativeRatio, 1)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
