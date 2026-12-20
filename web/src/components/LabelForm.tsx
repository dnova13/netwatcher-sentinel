import { useState, type ReactNode } from 'react'
import type { Label } from '../api/stage6'
import { flagLabel, LEGAL_FLAGS } from '../app/legalLabels'
import { NEGATIVE_EMOTIONS, POLARITIES, POSITIVE_EMOTIONS, type Polarity } from '../types'

/** 사람이 감정을 정하는 입력. 사람 검토와 정답 붙이기가 같이 쓴다. 문장이 바뀌면 key 로 새로 만든다. */
export function LabelForm({
  initial,
  submitLabel,
  busy,
  onSubmit,
  extra,
}: {
  initial?: Label
  submitLabel: string
  busy: boolean
  onSubmit: (label: Label) => void
  extra?: ReactNode
}) {
  const [polarity, setPolarity] = useState<Polarity | null>(initial?.polarity ?? null)
  const [primary, setPrimary] = useState<string | null>(initial?.primary ?? null)
  const [intensity, setIntensity] = useState(initial?.intensity ?? 2)
  const [flag, setFlag] = useState(initial?.legal_flag ?? '')
  const emotions = polarity === '긍정' ? POSITIVE_EMOTIONS : polarity === '부정' ? NEGATIVE_EMOTIONS : []

  function pickPolarity(p: Polarity) {
    setPolarity(p)
    setPrimary(p === initial?.polarity ? initial.primary : null)
  }

  return (
    <form
      className="label-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (!polarity) return
        // 사람이 극성·대표 감정을 그대로 두면 모델이 붙인 나머지 감정도 유지한다
        const same = polarity === initial?.polarity && primary === initial.primary
        onSubmit({
          polarity,
          primary,
          emotions: same ? initial.emotions : primary ? [primary] : [],
          intensity,
          legal_flag: flag || null,
        })
      }}
    >
      <Choice label="감정" options={POLARITIES} value={polarity} onPick={pickPolarity} />
      {emotions.length > 0 && (
        <Choice label="대표 감정" options={emotions} value={primary} onPick={setPrimary} />
      )}
      <Choice
        label="강도"
        options={[1, 2, 3]}
        value={intensity}
        onPick={setIntensity}
        text={(n) => ['약함', '보통', '강함'][n - 1]}
      />
      <label className="label-row">
        <span>법적 문제</span>
        <select value={flag} onChange={(e) => setFlag(e.target.value)}>
          <option value="">없음</option>
          {LEGAL_FLAGS.map((f) => (
            <option key={f} value={f}>{flagLabel(f)}</option>
          ))}
        </select>
      </label>
      <div className="actions">
        <button
          type="submit"
          className="primary"
          disabled={busy || !polarity || (polarity !== '중립' && !primary)}
        >
          {submitLabel}
        </button>
        {extra}
      </div>
    </form>
  )
}

function Choice<T extends string | number>({
  label,
  options,
  value,
  onPick,
  text = String,
}: {
  label: string
  options: readonly T[]
  value: T | null
  onPick: (v: T) => void
  text?: (v: T) => string
}) {
  return (
    <div className="label-row" role="group" aria-label={label}>
      <span>{label}</span>
      <div className="chips">
        {options.map((o) => (
          <button key={o} type="button" className="chip" aria-pressed={value === o} onClick={() => onPick(o)}>
            {text(o)}
          </button>
        ))}
      </div>
    </div>
  )
}
