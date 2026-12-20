import { useMemo, useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useApp } from '../app/context'
import { fmtNum, fmtShort } from '../app/format'
import { useAnalyze } from '../app/useAnalyze'
import { articlesInPage, cleanUrl, linkOf, needsPaste, newPasteKey, pageKind, pastedLinks, pastedSite, siteOf, splitComments, splitPosts, type PastedComment, type PasteKind, type SplitMode } from '../local/paste'
import { guideFor, knownFailure } from '../local/linkFailure'
import { LinkFailureNote } from './LinkFailureNote'

const MODES: [SplitMode, string][] = [
  ['auto', '자동'],
  ['time-first', '작성 시간이 본문 위에 있음'],
  ['time-last', '작성 시간이 본문 아래에 있음'],
  ['blank', '빈 줄마다 댓글 1개'],
  ['line', '한 줄마다 댓글 1개'],
]

const POST_MODES: [SplitMode, string][] = [
  ['auto', '자동 (작성일 기준)'],
  ['line', '한 줄마다 제목 1개'],
]

/**
 * local 모드: 링크를 넣으면 게시글 목록인지 글 하나인지 구별해 게시글 또는 댓글을 분석한다.
 * 링크가 기본이다. 링크로 안 되면 상세한 이유를 보여주고, 복사해서 붙여넣는 방법을 권한다.
 */
export function LocalAnalyze() {
  const { config } = useApp()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const analyze = useAnalyze((r) => navigate(`/sites/${r.siteId}`))
  const given = params.get('url') ?? ''
  const [url, setUrl] = useState(linkOf(given) ?? '')
  // 링크 없이 붙여넣은 글을 묶는 이름표. '더 붙여넣기'로 왔으면 앞 결과에 더한다
  const [pasteKey] = useState(() => (given && !linkOf(given) ? given : newPasteKey()))
  const [title, setTitle] = useState(params.get('title') ?? '')
  const [tab, setTab] = useState<'link' | 'paste'>(params.has('url') ? 'paste' : 'link')
  const [text, setText] = useState('')
  const [picked, setPicked] = useState<PasteKind | null>(null) // 사용자가 직접 고른 종류
  const [links, setLinks] = useState<Map<string, string>>(new Map())
  const [articles, setArticles] = useState<PastedComment[]>([]) // 복사한 목록에서 찾은 기사·글 링크
  const [copied, setCopied] = useState<'page' | 'youtube' | null>(null)
  const [mode, setMode] = useState<SplitMode>('auto')
  const [removed, setRemoved] = useState<Set<string>>(new Set())
  const [error, setError] = useState<string | null>(null)

  const guessed = pageKind(url)
  const kind = picked ?? guessed ?? 'comment'
  const noun = kind === 'post' ? '게시글' : '댓글'
  const clean = cleanUrl(url)
  const source = clean ? siteOf(clean) : copied // 링크가 없으면 복사한 내용을 보고 짐작한다
  const youtube = source === 'youtube'
  const whole = clean ? needsPaste(url) : source === 'page' // 페이지 전체를 복사해 분석하는 사이트
  const blocked = knownFailure(url) // 서버에 묻지 않아도 안 되는 것을 아는 사이트
  const failure = tab === 'link' ? (blocked ?? analyze.failure) : null
  const pasting = tab === 'paste' || (!!failure && guideFor(failure.reason).paste)
  const byLink = tab === 'link' && !blocked
  const comments = useMemo(() => {
    const found =
      kind === 'comment'
        ? splitComments(text, mode, undefined, whole)
        : whole && mode === 'auto' && articles.length && text.trim()
          ? articles
          : splitPosts(text, mode, { youtube })
    return found.filter((c) => !removed.has(c.id))
  }, [text, mode, removed, kind, youtube, whole, articles])
  const max = config.max_items_per_analysis
  const over = comments.length > max

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (byLink) {
      if (!cleanUrl(url)) {
        setError('http 또는 https 로 시작하는 링크를 넣어 주세요.')
        return
      }
      setError(null)
      await analyze.start(url.trim())
      return
    }
    await submitPaste()
  }

  async function submitPaste() {
    const link = url.trim() ? cleanUrl(url) : pasteKey
    if (!link) {
      setError('링크는 http 또는 https 로 시작해야 합니다. 링크 없이 분석하려면 비워 두세요.')
      return
    }
    if (!comments.length || over) return
    setError(null)
    // 한도로 일부만 끝나면 입력이 남는다. 나중에 다시 누르면 남은 댓글만 분석한다
    await analyze.start({ url: link, title: title.trim() || null, kind, comments, links })
  }

  const steps = (
    <ol className="paste-steps small">
      {kind === 'post' ? (
        <li>목록 페이지를 엽니다.</li>
      ) : (
        <li>글을 열고 댓글 '더보기'가 있으면 모두 펼칩니다.</li>
      )}
      <li>
        {whole
          ? '전체 선택(⌘A) → 복사(⌘C) 합니다. 메뉴와 본문은 알아서 버립니다.'
          : `${noun} 부분을 끌어서 선택하고 복사(⌘C) 합니다. 여러 쪽이면 이어서 붙여넣으면 됩니다.`}
      </li>
      <li>아래 칸에 붙여넣습니다(⌘V).</li>
    </ol>
  )

  const messages = (
    <>
      {(error ?? analyze.error) && <p className="error" role="alert">{error ?? analyze.error}</p>}
      {analyze.notice && <p className="notice">{analyze.notice}</p>}
    </>
  )

  return (
    <section className="card">
      <form onSubmit={submit}>
        <h2>링크 분석</h2>
        <p className="muted small">
          {tab === 'link'
            ? `게시글 목록 링크면 게시글 제목을, 글 하나의 링크면 그 댓글을 분석합니다. 최신 ${fmtNum(max)}건까지 보고, 결과는 이 브라우저에만 저장됩니다.`
            : `복사한 게시글 제목이나 댓글을 분석합니다. 한 번에 ${fmtNum(max)}개까지 되고, 결과는 이 브라우저에만 저장됩니다.`}
        </p>
        <div className="chips tabs" role="group" aria-label="분석 방법">
          {(['link', 'paste'] as const).map((k) => (
            <button
              key={k}
              type="button"
              className="chip"
              aria-pressed={tab === k}
              disabled={analyze.running}
              onClick={() => {
                setTab(k)
                setError(null)
              }}
            >
              {k === 'link' ? '링크' : '붙여넣기'}
            </button>
          ))}
        </div>
        {tab === 'link' && (
          <div className="add-form">
            <input
              type="url"
              required
              aria-label="분석할 링크"
              placeholder="https://"
              value={url}
              disabled={analyze.running}
              onChange={(e) => {
                setUrl(e.target.value)
                setPicked(null)
                setMode('auto')
                setError(null)
                analyze.reset()
              }}
            />
            {byLink && <button type="submit" className="primary" disabled={analyze.running}>분석</button>}
          </div>
        )}
        {guessed && byLink && !failure && (
          <p className="small" role="status">
            {guessed === 'post' ? '게시글 목록입니다. 게시글 제목을 분석합니다.' : '글 하나입니다. 댓글을 분석합니다.'}
          </p>
        )}
        {!pasting && messages}
        {failure && <LinkFailureNote failure={failure}>{steps}</LinkFailureNote>}
        {pasting && (
          <div className="paste-area">
            <div className="label-row" role="group" aria-label="분석할 것">
              <span>분석할 것</span>
              <div className="chips">
                {(['post', 'comment'] as const).map((k) => (
                  <button
                    key={k}
                    type="button"
                    className="chip"
                    aria-pressed={kind === k}
                    onClick={() => {
                      setPicked(k)
                      setMode('auto')
                    }}
                  >
                    {k === 'post' ? '게시글 목록' : '글 하나의 댓글'}
                  </button>
                ))}
                <span className="muted small">
                  {picked
                    ? '직접 골랐습니다.'
                    : guessed
                      ? '주소를 보고 정했습니다.'
                      : '복사한 것에 맞게 골라 주세요.'}
                </span>
              </div>
            </div>
            <label className="field">
              <span>복사한 {noun}</span>
              <textarea
                rows={8}
                value={text}
                onPaste={(e) => {
                  const html = e.clipboardData.getData('text/html')
                  if (!html) return
                  setCopied(pastedSite(html))
                  setLinks((old) => new Map([...old, ...pastedLinks(html)]))
                  setArticles((old) => [...new Map([...old, ...articlesInPage(html)].map((c) => [c.id, c])).values()])
                }}
                onChange={(e) => {
                  setText(e.target.value)
                  setRemoved(new Set())
                  if (!e.target.value.trim()) setArticles([])
                }}
              />
            </label>
            {text.trim() && (
              <>
                <label className="field">
                  <span>나누는 방법 (아래 미리보기가 이상하면 바꿔 보세요)</span>
                  <select value={mode} onChange={(e) => setMode(e.target.value as SplitMode)}>
                    {(kind === 'post' ? POST_MODES : MODES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </label>
                <p className="small" role="status">
                  <strong>{noun} {fmtNum(comments.length)}개</strong>를 찾았습니다.
                  {over && <span className="error"> 한 번에 {fmtNum(max)}개까지 분석합니다. 나눠서 붙여넣어 주세요.</span>}
                </p>
                <ul className="paste-preview" aria-label="나눈 결과 미리보기">
                  {comments.map((c) => (
                    <li key={c.id}>
                      <div>
                        <div className="muted small">
                          {c.author ?? '작성자 모름'} · {c.postedAt ? fmtShort(c.postedAt) : '작성일 모름'}
                        </div>
                        <div className="paste-body">{c.body}</div>
                      </div>
                      <button
                        type="button"
                        className="link-button small"
                        aria-label={`빼기: ${c.body.slice(0, 30)}`}
                        onClick={() => setRemoved((s) => new Set(s).add(c.id))}
                      >
                        빼기
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
            <label className="field">
              <span>{kind === 'post' ? '게시판 이름' : '글 제목'} (선택)</span>
              <input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
            </label>
            {tab === 'paste' && (
              <label className="field">
                <span>원래 링크 (선택)</span>
                <input
                  type="url"
                  placeholder="https://"
                  value={url}
                  onChange={(e) => {
                    setUrl(e.target.value)
                    setError(null)
                  }}
                />
                <span className="muted small">나중에 원래 글을 찾아갈 때 씁니다. 같은 링크로 또 붙여넣으면 앞 결과에 더해집니다.</span>
              </label>
            )}
            {messages}
            <div className="actions">
              <button type="button" className="primary" disabled={analyze.running || !comments.length || over} onClick={() => void submitPaste()}>
                {comments.length ? `${fmtNum(comments.length)}개 분석` : '분석'}
              </button>
            </div>
          </div>
        )}
      </form>
    </section>
  )
}
