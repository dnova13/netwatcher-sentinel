import { useQuery } from '@tanstack/react-query'
import { useApp } from '../app/context'
import { fmtNum } from '../app/format'
import { toCSV } from '../data/aggregate'
import { FlaggedTable } from '../components/FlaggedTable'
import type { Flagged } from '../types'

function download(name: string, content: string, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

function stamp(): string {
  return new Date().toISOString().slice(0, 16).replace(/[:T]/g, '')
}

export function LegalPage() {
  const { config, source } = useApp()
  const flagged = useQuery({ queryKey: ['flagged', 'all'], queryFn: () => source.listFlagged() })
  const rows: Flagged[] = flagged.data ?? []
  return (
    <>
      <section className="section-head">
        <div>
          <h2>법적 검토</h2>
          <p className="muted small">
            모델이 모욕·명예훼손 의심·협박 등으로 표시한 댓글과 글입니다. 법적 판단이 아니라 사람이 검토할 후보입니다.
          </p>
        </div>
        <div className="actions">
          <button type="button" disabled={!rows.length} onClick={() => download(`법적검토_${stamp()}.csv`, toCSV(rows), 'text/csv;charset=utf-8')}>
            CSV 내보내기
          </button>
          <button
            type="button"
            disabled={!rows.length}
            onClick={() => download(`법적검토_${stamp()}.json`, JSON.stringify(rows, null, 2), 'application/json')}
          >
            JSON 내보내기
          </button>
        </div>
      </section>
      {config.storage_mode === 'local' && (
        <p className="notice">
          이 목록은 이 브라우저에만 저장됩니다. 서버 캡처·시점 증명·변조 방지 저장은 db 모드에서만 제공됩니다. 증거로 쓰려면
          원문이 지워지기 전에 화면 캡처를 따로 남기세요.
        </p>
      )}
      {flagged.isPending && <p className="muted">불러오는 중…</p>}
      {flagged.error && <p className="error">{flagged.error.message}</p>}
      {flagged.data && (
        <section className="card">
          <p className="muted small">{fmtNum(rows.length)}건</p>
          <FlaggedTable rows={rows} />
        </section>
      )}
    </>
  )
}
