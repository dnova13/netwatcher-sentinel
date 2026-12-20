// 화면 위쪽 표시줄: 어느 메뉴에 있든 분석 진행률과 끝난 소식을 보여준다
import { Link, useLocation } from 'react-router-dom'
import { useAnalyzeState } from '../app/analyzeContext'
import { linkOf } from '../local/paste'
import { guideFor } from '../local/linkFailure'
import { ProgressBar } from './ProgressBar'

export function AnalyzeStatus() {
  const { job, progress, running, outcome, cancel, dismiss } = useAnalyzeState()
  const { pathname } = useLocation()

  if (running) {
    return (
      <section className="analyze-status" aria-label="분석 진행 상황">
        <div className="analyze-status-name small">{job ? (job.title ?? linkOf(job.url) ?? '붙여넣은 글') : '분석을 시작하는 중'}</div>
        {progress && <ProgressBar progress={progress} onCancel={job ? () => void cancel() : undefined} />}
        <p className="muted small">새로고침하거나 창을 닫아도 서버에서 계속 분석합니다. 이 브라우저로 다시 열면 이어서 보입니다.</p>
      </section>
    )
  }
  if (!outcome) return null

  const { result, failure, error, notice } = outcome
  const name = outcome.title ?? linkOf(outcome.url) ?? '붙여넣은 글'
  const message = failure?.message ?? error ?? notice ?? '분석이 끝났습니다.'
  const paste = failure && guideFor(failure.reason).paste
  return (
    <section className="analyze-status" role={failure || error ? 'alert' : 'status'}>
      <div className="analyze-status-name small">{name}</div>
      <div className="progress-row">
        <span className={failure || error ? 'error' : undefined}>{message}</span>
        <span className="analyze-status-actions">
          {result && pathname !== `/sites/${result.siteId}` && (
            <Link to={`/sites/${result.siteId}`} onClick={dismiss}>결과 보기</Link>
          )}
          {paste && (
            <Link to={`/?${new URLSearchParams({ url: outcome.url })}`} onClick={dismiss}>붙여넣기로 분석</Link>
          )}
          <button type="button" className="link-button" onClick={dismiss}>닫기</button>
        </span>
      </div>
    </section>
  )
}
