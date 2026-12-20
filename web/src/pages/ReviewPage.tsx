import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getReviewQueue, resolveReview, type Label, type ReviewItem } from '../api/stage6'
import { useApp } from '../app/context'
import { fmtNum, fmtPct, platformLabel } from '../app/format'
import { flagLabel, MODE_LABEL, REASON_LABEL } from '../app/legalLabels'
import { LabelForm } from '../components/LabelForm'

export function ReviewPage() {
  const { config } = useApp()
  const queue = useQuery({
    queryKey: ['review'],
    queryFn: getReviewQueue,
    enabled: config.storage_mode === 'db',
    refetchOnWindowFocus: false,
  })
  if (config.storage_mode !== 'db') {
    return <p className="notice">사람 검토는 서버 저장(db) 모드에서만 쓸 수 있습니다.</p>
  }
  return (
    <>
      <div>
        <h2>사람 검토{queue.data ? ` ${fmtNum(queue.data.total)}건` : ''}</h2>
        <p className="muted small">
          모델의 확신이 낮거나, 모델끼리 판정이 갈렸거나, 법적 문제가 표시된 글입니다. 여기서 정한 판정이 최종 결과가 됩니다.
        </p>
      </div>
      {queue.isPending && <p className="muted">불러오는 중…</p>}
      {queue.error && <p className="error">{queue.error.message}</p>}
      {queue.data?.items.length === 0 && <p className="muted empty">검토할 글이 없습니다.</p>}
      {queue.data?.items.map((r) => <ReviewCard key={r.id} item={r} />)}
    </>
  )
}

function ReviewCard({ item }: { item: ReviewItem }) {
  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: (label: Label) => resolveReview(item.id, label),
    onSuccess: () => qc.invalidateQueries(),
  })
  return (
    <section className="card review-card">
      <div>
        <p className="small muted">
          <span className="tag">{REASON_LABEL[item.reason] ?? item.reason}</span>
          {platformLabel(item.platform)} ·{' '}
          {item.url ? (
            <a href={item.url} target="_blank" rel="noreferrer noopener">{item.post_title ?? '원문 열기'}</a>
          ) : (
            item.post_title
          )}
        </p>
        <p className="review-body">{item.body}</p>
        <div className="table-wrap">
          <table className="table compact">
            <thead><tr><th>모델</th><th>판정</th><th className="num">강도</th><th>법적 문제</th><th className="num">확신</th></tr></thead>
            <tbody>
              {item.votes.map((v, i) => (
                <tr key={i}>
                  <td className="small">{v.model}<div className="muted">{MODE_LABEL[v.mode] ?? v.mode}</div></td>
                  {v.status === 'ok' ? (
                    <>
                      <td>{v.polarity}{v.primary && ` · ${v.primary}`}</td>
                      <td className="num">{v.intensity}</td>
                      <td>
                        {v.legal_flag ? <span className="flag">{flagLabel(v.legal_flag)}</span> : '-'}
                        {v.legal_reason && <div className="muted small">{v.legal_reason}</div>}
                      </td>
                      <td className="num">{v.confidence === null ? '-' : fmtPct(v.confidence)}</td>
                    </>
                  ) : (
                    <td colSpan={4} className="muted">{v.status === 'blocked' ? '모델이 답변을 거부함' : '답변 형식 오류'}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div>
        <LabelForm initial={item.current} submitLabel="이 판정으로 확정" busy={save.isPending} onSubmit={(l) => save.mutate(l)} />
        {save.error && <p className="error" role="alert">{save.error.message}</p>}
      </div>
    </section>
  )
}
