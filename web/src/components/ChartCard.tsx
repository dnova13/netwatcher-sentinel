import { useState, type ReactNode } from 'react'

interface Props {
  title: string
  subtitle?: string
  /** 표로 보기 (색을 구분하기 어려운 경우를 위한 대체 보기) */
  table?: ReactNode
  children: ReactNode
  empty?: boolean
}

export function ChartCard({ title, subtitle, table, children, empty }: Props) {
  const [asTable, setAsTable] = useState(false)
  return (
    <section className="card">
      <header className="card-head">
        <div>
          <h3>{title}</h3>
          {subtitle && <p className="muted small">{subtitle}</p>}
        </div>
        {table && !empty && (
          <button type="button" className="link-button" onClick={() => setAsTable((v) => !v)}>
            {asTable ? '차트로 보기' : '표로 보기'}
          </button>
        )}
      </header>
      {empty ? <p className="muted empty">아직 데이터가 없습니다.</p> : asTable ? table : children}
    </section>
  )
}
