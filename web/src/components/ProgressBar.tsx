import { progressText } from '../app/useAnalyze'
import type { Progress } from '../local/analyze'

export function ProgressBar({ progress, onCancel }: { progress: Progress; onCancel?: () => void }) {
  const ratio = progress.stage === 'classify' && progress.total ? progress.done / progress.total : null
  return (
    <div className="progress" role="status" aria-live="polite">
      <div className="progress-track">
        <div
          className={`progress-fill ${ratio === null ? 'indeterminate' : ''}`}
          style={ratio === null ? undefined : { width: `${Math.round(ratio * 100)}%` }}
        />
      </div>
      <div className="progress-row">
        <span className="small">{progressText(progress)}</span>
        {onCancel && (
          <button type="button" className="link-button" onClick={onCancel}>
            취소
          </button>
        )}
      </div>
    </div>
  )
}
