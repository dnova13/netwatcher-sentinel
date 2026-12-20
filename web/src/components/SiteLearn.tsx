import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { analyzeSite, getSiteProfile, verifySite } from '../api/stage6'
import { fmtDateTime, fmtNum } from '../app/format'

/** 처음 보는 사이트: 댓글 위치 분석 → 미리보기를 보고 사람이 확인 → 등록 */
export function SiteLearn({ url, onReady, onClose }: { url: string; onReady: () => void; onClose: () => void }) {
  const [id, setId] = useState<number | null>(null)
  const start = useMutation({ mutationFn: () => analyzeSite(url), onSuccess: (p) => setId(p.id) })
  const profile = useQuery({
    queryKey: ['site-profile', id],
    queryFn: () => getSiteProfile(id as number),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data?.status === 'analyzing' || !q.state.data ? 2000 : false),
  })
  const verify = useMutation({
    mutationFn: (choice: number | null) => verifySite(id as number, choice),
    onSuccess: (p) => (p.status === 'verified' ? onReady() : void profile.refetch()),
  })
  const p = profile.data
  const error = start.error ?? profile.error ?? verify.error

  return (
    <div className="site-learn">
      {id === null && (
        <>
          <p>처음 보는 사이트입니다. 페이지를 열어 댓글이 어디에 있는지 찾아볼까요? 결과를 직접 확인한 뒤에 수집을 시작합니다.</p>
          <div className="actions">
            <button type="button" className="primary" disabled={start.isPending} onClick={() => start.mutate()}>댓글 위치 찾기</button>
            <button type="button" onClick={onClose}>취소</button>
          </div>
        </>
      )}
      {id !== null && (!p || p.status === 'analyzing') && !error && (
        <p className="muted" role="status">페이지를 읽고 댓글 위치를 찾는 중입니다. 1분쯤 걸릴 수 있습니다.</p>
      )}
      {p?.status === 'draft' && (
        <>
          <p>{p.domain}에서 찾은 결과입니다. 실제 댓글과 같은 것을 고르세요.</p>
          {p.candidates.map((c, i) => (
            <div key={i} className="learn-option">
              <div className="card-head">
                <strong>{p.candidates.length > 1 ? `후보 ${i + 1} · ` : ''}{fmtNum(c.count)}건</strong>
                <button type="button" className="primary" disabled={verify.isPending} onClick={() => verify.mutate(i)}>맞습니다</button>
              </div>
              <div className="table-wrap">
                <table className="table compact">
                  <thead><tr><th>작성자</th><th>작성 시각</th><th>본문</th></tr></thead>
                  <tbody>
                    {c.samples.map((s, j) => (
                      <tr key={j}>
                        <td className="nowrap">{s.author ?? '-'}</td>
                        <td className="nowrap">{fmtDateTime(s.posted_at)}</td>
                        <td className="body-cell">{s.body}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
          <button type="button" disabled={verify.isPending} onClick={() => verify.mutate(null)}>맞는 것이 없습니다</button>
        </>
      )}
      {(p?.status === 'failed' || p?.status === 'rejected') && (
        <p>
          {p.status === 'rejected' ? '이 사이트는 자동으로 읽지 못합니다.' : p.fail_reason}{' '}
          <Link to="/paste">직접 붙여넣기</Link>
        </p>
      )}
      {error && <p className="error" role="alert">{error.message}</p>}
    </div>
  )
}
