import { Link } from 'react-router-dom'
import { fmtDateTime, fmtPct, platformLabel } from '../app/format'
import { EVIDENCE_LABEL, REVIEW_LABEL } from '../app/legalLabels'
import type { Flagged } from '../types'

export function FlaggedTable({ rows, showSite = true }: { rows: Flagged[]; showSite?: boolean }) {
  if (!rows.length) return <p className="muted empty">법적 검토 대상 글이 없습니다.</p>
  // db 모드에서만 서버가 검토·증거 상태를 준다
  const review = rows.some((r) => r.candidateId != null)
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>플래그</th>
            <th style={{ width: '38%' }}>원문</th>
            <th>작성자 표기</th>
            {showSite && <th>출처</th>}
            <th>작성 / 수집</th>
            {review && <th>검토 / 증거</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className={r.deleted ? 'deleted' : undefined}>
              <td>
                <span className="flag">{r.legalFlag}</span>
                {r.confidence !== null && <div className="muted small">신뢰도 {fmtPct(r.confidence)}</div>}
              </td>
              <td className="body-cell">
                {r.kind === 'post' && <span className="tag">글</span>}
                {r.deleted && <span className="tag">삭제됨</span>}
                {r.itemUrl ? (
                  <a href={r.itemUrl} target="_blank" rel="noreferrer noopener">{r.body ?? '(본문 없음)'}</a>
                ) : (
                  (r.body ?? '(본문 없음)')
                )}
                {r.legalReason && <div className="muted small">사유: {r.legalReason}</div>}
              </td>
              <td>
                {r.author ?? <span className="muted">-</span>}
                {r.authorId && <div className="muted small mono">{r.authorId}</div>}
              </td>
              {showSite && (
                <td>
                  <Link to={`/sites/${r.siteId}`}>{r.siteTitle ?? r.siteUrl}</Link>
                  <div className="muted small">{platformLabel(r.platform)}</div>
                </td>
              )}
              <td className="nowrap small">
                {fmtDateTime(r.postedAt)}
                <div className="muted">{fmtDateTime(r.collectedAt)}</div>
              </td>
              {review && (
                <td className="nowrap small">
                  {r.candidateId != null && r.reviewStatus && r.evidenceStatus ? (
                    <Link to={`/legal/${r.candidateId}`}>
                      {REVIEW_LABEL[r.reviewStatus]}
                      <div className={r.evidenceStatus === 'failed' ? 'error-inline' : 'muted'}>
                        {EVIDENCE_LABEL[r.evidenceStatus]}
                        {r.evidenceCount ? ` · 파일 ${r.evidenceCount}` : ''}
                      </div>
                    </Link>
                  ) : (
                    <span className="muted">후보 등록 전</span>
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
