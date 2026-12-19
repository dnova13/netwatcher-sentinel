interface Props {
  label: string
  value: string
  note?: string
  tone?: 'default' | 'alert'
}

export function StatTile({ label, value, note, tone = 'default' }: Props) {
  return (
    <div className={`tile ${tone}`}>
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      {note && <div className="tile-note">{note}</div>}
    </div>
  )
}
