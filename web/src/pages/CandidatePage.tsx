import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { getCandidate, openEvidence, requestCapture, updateCandidate, uploadEvidence } from '../api/legal'
import { useApp } from '../app/context'
import { fmtDateTime, platformLabel } from '../app/format'
import { EVIDENCE_LABEL, FILE_KIND_LABEL, REVIEW_LABEL, fmtBytes } from '../app/legalLabels'
import type { Candidate, ReviewStatus } from '../types'

const STATUSES = Object.keys(REVIEW_LABEL) as ReviewStatus[]

export function CandidatePage() {
  const { config } = useApp()
  const id = Number(useParams().id)
  const qc = useQueryClient()
  const cand = useQuery({
    queryKey: ['candidate', id],
    queryFn: () => getCandidate(id),
    enabled: config.storage_mode === 'db' && Number.isFinite(id),
    // 열람할 때마다 서버 감사 로그에 남으므로 창 전환마다 다시 부르지 않는다
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    // 확보 중이면 몇 초마다 다시 본다
    refetchInterval: (q) => (['pending', 'capturing'].includes(q.state.data?.evidence_status ?? '') ? 4000 : false),
  })

  if (config.storage_mode !== 'db') {
    return <p className="notice">증거 확보와 검토는 db 모드에서만 제공됩니다.</p>
  }
  if (cand.isPending) return <p className="muted">불러오는 중…</p>
  if (cand.error) return <p className="error">{cand.error.message}</p>

  const c = cand.data
  const refresh = (next: Candidate) => {
    qc.setQueryData(['candidate', id], next)
    void qc.invalidateQueries({ queryKey: ['flagged'] })
  }
  return (
    <>
      <p className="small">
        <Link to="/legal">← 법적 검토 목록</Link>
      </p>
      <section className="section-head">
        <div>
          <h2>
            <span className="flag">{c.flag}</span> 법적 검토 #{c.id}
          </h2>
          <p className="muted small">
            {platformLabel(c.platform ?? '')} · 판정 {c.judged_by ?? '-'} · 후보 등록 {fmtDateTime(c.created_at)}
          </p>
        </div>
      </section>
      <div className="candidate-grid">
        <section className="card">
          <h3>원문 스냅샷</h3>
          <p className="snapshot">{c.body_snapshot}</p>
          {c.reason && <p className="muted small">판정 사유: {c.reason}</p>}
          <dl className="facts">
            <dt>작성자 표기</dt>
            <dd>{c.author_display ?? '-'}</dd>
            <dt>플랫폼 작성자 ID</dt>
            <dd className="mono">{c.author_platform_id ?? '-'}</dd>
            <dt>작성 시각</dt>
            <dd>{fmtDateTime(c.posted_at)}</dd>
            <dt>수집 시각</dt>
            <dd>{fmtDateTime(c.collected_at)}</dd>
            <dt>게시글</dt>
            <dd>
              {c.post_url ? (
                <a href={c.post_url} target="_blank" rel="noreferrer noopener">
                  {c.post_title ?? c.post_url}
                </a>
              ) : (
                '-'
              )}
            </dd>
            <dt>{c.kind === 'post' ? '글 주소' : '댓글 주소'}</dt>
            <dd className="break">
              {c.comment_url ? (
                <a href={c.comment_url} target="_blank" rel="noreferrer noopener">
                  {c.comment_url}
                </a>
              ) : (
                '-'
              )}
            </dd>
            <dt>본문 해시 (SHA-256)</dt>
            <dd className="mono break small">{c.body_hash}</dd>
          </dl>
        </section>
        <ReviewCard cand={c} onSaved={refresh} />
      </div>
      <EvidenceCard cand={c} onChanged={() => void cand.refetch()} />
    </>
  )
}

function ReviewCard({ cand, onSaved }: { cand: Candidate; onSaved: (c: Candidate) => void }) {
  const [status, setStatus] = useState<ReviewStatus>(cand.status)
  const [note, setNote] = useState(cand.reviewer_note ?? '')
  const save = useMutation({
    mutationFn: () => updateCandidate(cand.id, { status, reviewer_note: note.trim() || null }),
    onSuccess: onSaved,
  })
  const dirty = status !== cand.status || (note.trim() || null) !== cand.reviewer_note
  return (
    <section className="card">
      <h3>검토</h3>
      <p className="muted small">모델 판정은 법적 판단이 아닙니다. 사람이 확인한 결과를 남겨 두세요. 바꾼 내용은 기록에 남습니다.</p>
      <label className="field">
        <span>상태</span>
        <select value={status} onChange={(e) => setStatus(e.target.value as ReviewStatus)}>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {REVIEW_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>메모</span>
        <textarea rows={5} value={note} maxLength={5000} onChange={(e) => setNote(e.target.value)} />
      </label>
      <div className="actions">
        <button type="button" className="primary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? '저장 중…' : '저장'}
        </button>
        {save.isSuccess && !dirty && <span className="muted small">저장했습니다.</span>}
      </div>
      {save.error && <p className="error">{save.error.message}</p>}
    </section>
  )
}

function EvidenceCard({ cand, onChanged }: { cand: Candidate; onChanged: () => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [note, setNote] = useState('')
  const [openError, setOpenError] = useState<string | null>(null)
  const capture = useMutation({ mutationFn: () => requestCapture(cand.id), onSuccess: onChanged })
  const upload = useMutation({
    mutationFn: () => uploadEvidence(cand.id, file as File, note),
    onSuccess: () => {
      setFile(null)
      setNote('')
      onChanged()
    },
  })
  const open = (fileId: number, part: 'file' | 'tsr') =>
    openEvidence(fileId, part).catch((e: Error) => setOpenError(e.message))
  const busy = cand.evidence_status === 'pending' || cand.evidence_status === 'capturing'

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h3>증거</h3>
          <p className="muted small">
            상태: <span className="badge">{EVIDENCE_LABEL[cand.evidence_status]}</span>
            {cand.evidence_error && <span className="error-inline"> {cand.evidence_error}</span>}
          </p>
        </div>
        <button type="button" disabled={busy || capture.isPending} onClick={() => capture.mutate()}>
          {busy ? '확보 중…' : '다시 확보'}
        </button>
      </div>
      <p className="muted small">
        파일마다 SHA-256 해시와 시점 증명(RFC 3161) 토큰을 남기고, 지우거나 덮어쓸 수 없는 저장소에 보관합니다. 열람 링크는{' '}
        몇 분 뒤 만료되며 열람할 때마다 기록에 남습니다.
      </p>
      {capture.error && <p className="error">{capture.error.message}</p>}
      {openError && <p className="error">{openError}</p>}
      {cand.files.length === 0 ? (
        <p className="muted empty">아직 확보한 파일이 없습니다.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>종류</th>
                <th>확보 시각</th>
                <th>크기</th>
                <th>SHA-256</th>
                <th>시점 증명</th>
                <th aria-label="열기" />
              </tr>
            </thead>
            <tbody>
              {cand.files.map((f) => (
                <tr key={f.id}>
                  <td>
                    {FILE_KIND_LABEL[f.kind] ?? f.kind}
                    {f.note && <div className="muted small">{f.note}</div>}
                  </td>
                  <td className="nowrap small">{fmtDateTime(f.captured_at ?? f.created_at)}</td>
                  <td className="nowrap small">{fmtBytes(f.size_bytes)}</td>
                  <td className="mono small" title={f.sha256}>
                    {f.sha256.slice(0, 16)}…
                  </td>
                  <td className="nowrap small">
                    {f.tsa_status === 'granted' ? (
                      <button type="button" className="link" onClick={() => void open(f.id, 'tsr')}>
                        {fmtDateTime(f.tsa_time)} 토큰
                      </button>
                    ) : (
                      <span className="muted">{f.tsa_status === 'failed' ? '실패' : '없음'}</span>
                    )}
                  </td>
                  <td>
                    <button type="button" onClick={() => void open(f.id, 'file')}>
                      {(f.content_type ?? '').startsWith('image/') || f.content_type === 'application/pdf' ? '열기' : '내려받기'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form
        className="upload"
        onSubmit={(e) => {
          e.preventDefault()
          if (file) upload.mutate()
        }}
      >
        <h4>직접 확보한 파일 올리기</h4>
        <p className="muted small">자동 확보가 안 되는 사이트(로그인 필요, 차단)는 직접 찍은 캡처를 올리세요. PNG·JPG·WEBP·PDF·HTML·MHTML·MP4, 30MB까지.</p>
        <input type="file" accept=".png,.jpg,.jpeg,.webp,.pdf,.html,.mhtml,.mp4" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <input type="text" placeholder="메모 (선택)" value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
        <button type="submit" disabled={!file || upload.isPending}>
          {upload.isPending ? '올리는 중…' : '올리기'}
        </button>
        {upload.error && <p className="error">{upload.error.message}</p>}
      </form>
    </section>
  )
}
