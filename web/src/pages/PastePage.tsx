import { useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { uploadEvidence } from '../api/legal'
import { paste, type PasteResult } from '../api/stage6'
import { useApp } from '../app/context'
import { fmtNum } from '../app/format'
import { flagLabel, LEGAL_FLAGS } from '../app/legalLabels'

const EMPTY = { body: '', author: '', postedAt: '', flag: '' }

/** 자동 수집이 막힌 사이트의 글을 직접 옮겨 적는 화면. 서버는 그 사이트에 접속하지 않는다. */
export function PastePage() {
  const { config } = useApp()
  const qc = useQueryClient()
  const [url, setUrl] = useState('')
  const [title, setTitle] = useState('')
  const [kind, setKind] = useState<'comment' | 'post'>('comment')
  const [item, setItem] = useState(EMPTY)
  const [file, setFile] = useState<File | null>(null)
  const [fileKey, setFileKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<PasteResult | null>(null)

  if (config.storage_mode !== 'db') {
    return <p className="notice">직접 붙여넣기는 서버 저장(db) 모드에서만 쓸 수 있습니다.</p>
  }
  const set = (patch: Partial<typeof EMPTY>) => setItem((v) => ({ ...v, ...patch }))

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setDone(null)
    try {
      const res = await paste({
        url: url.trim(),
        title: title.trim() || null,
        items: [
          {
            body: item.body,
            author: item.author.trim() || null,
            // 입력한 시각은 한국 시간으로 보낸다
            posted_at: item.postedAt ? `${item.postedAt}:00+09:00` : null,
            kind,
            legal_flag: item.flag || null,
          },
        ],
      })
      setDone(res)
      // 글은 이미 저장됐으므로 캡처만 실패해도 본문 칸은 비운다
      setItem(EMPTY)
      const capture = file
      setFile(null)
      setFileKey((k) => k + 1)
      if (capture && res.candidate_ids.length) {
        await uploadEvidence(res.candidate_ids[0], capture, '직접 붙여넣기와 함께 올린 캡처').catch((err: Error) =>
          setError(`글은 저장했지만 캡처를 올리지 못했습니다: ${err.message} 법적 검토 화면에서 다시 올려 주세요.`),
        )
      }
      await qc.invalidateQueries()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div>
        <h2>직접 붙여넣기</h2>
        <p className="muted small">
          에펨코리아, 네이버·다음 뉴스처럼 자동 수집이 막힌 사이트의 글을 옮겨 적습니다. 서버는 이 링크에 접속하지 않습니다.
        </p>
      </div>
      <form className="card paste-form" onSubmit={submit}>
        <label className="field">
          <span>글 링크</span>
          <input type="url" required value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" />
        </label>
        <label className="field">
          <span>글 제목 (선택)</span>
          <input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <div className="label-row" role="group" aria-label="종류">
          <span>종류</span>
          <div className="chips">
            <button type="button" className="chip" aria-pressed={kind === 'comment'} onClick={() => setKind('comment')}>댓글</button>
            <button type="button" className="chip" aria-pressed={kind === 'post'} onClick={() => setKind('post')}>게시글</button>
          </div>
        </div>
        <label className="field">
          <span>본문</span>
          <textarea required rows={5} maxLength={10000} value={item.body} onChange={(e) => set({ body: e.target.value })} />
        </label>
        <div className="form-pair">
          <label className="field">
            <span>닉네임 (선택)</span>
            <input value={item.author} maxLength={200} onChange={(e) => set({ author: e.target.value })} />
          </label>
          <label className="field">
            <span>작성 시각 (선택, 한국 시간)</span>
            <input type="datetime-local" value={item.postedAt} onChange={(e) => set({ postedAt: e.target.value })} />
          </label>
        </div>
        <label className="field">
          <span>법적 검토</span>
          <select value={item.flag} onChange={(e) => set({ flag: e.target.value })}>
            <option value="">모델 판정에 맡기기</option>
            {LEGAL_FLAGS.map((f) => (
              <option key={f} value={f}>바로 보내기: {flagLabel(f)}</option>
            ))}
          </select>
        </label>
        {item.flag ? (
          <label className="field">
            <span>화면 캡처 (선택)</span>
            <input
              key={fileKey}
              type="file"
              accept=".png,.jpg,.jpeg,.webp,.pdf,.html,.mhtml,.mp4"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
        ) : (
          <p className="muted small">캡처는 법적 검토로 보낸 글에만 붙일 수 있습니다. 모델이 나중에 표시한 글은 법적 검토 화면에서 올리세요.</p>
        )}
        <div className="actions">
          <button type="submit" className="primary" disabled={busy}>{busy ? '저장 중…' : '저장하고 분석'}</button>
        </div>
        {error && <p className="error" role="alert">{error}</p>}
        {done && (
          <p className="notice" role="status">
            {done.added ? `${fmtNum(done.added)}건을 저장했습니다. 곧 분류됩니다.` : '이미 저장한 글입니다.'}{' '}
            <Link to={`/sites/${done.target_id}`}>분석 결과 보기</Link>
            {done.candidate_ids[0] && (
              <> · <Link to={`/legal/${done.candidate_ids[0]}`}>법적 검토 보기</Link></>
            )}
          </p>
        )}
      </form>
    </>
  )
}
