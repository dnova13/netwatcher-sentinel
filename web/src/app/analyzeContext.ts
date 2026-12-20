import { createContext, useContext } from 'react'
import type { AnalyzeResult, PasteInput, Progress } from '../local/analyze'
import type { JobRow } from '../local/db'
import type { LinkFailure } from '../local/linkFailure'

/** 분석이 끝난 모양. 시작한 화면이 남아 있으면 그 화면이, 아니면 위쪽 표시줄이 보여준다. */
export interface Outcome {
  url: string
  title: string | null
  result: AnalyzeResult | null
  failure: LinkFailure | null // 링크로 읽지 못한 이유
  error: string | null
  notice: string | null
}

/** 시작할 것: 링크, 붙여넣은 글, 또는 저장해 둔 글 다시 판정 */
export type StartInput = string | PasteInput | { rejudge: number; url: string }

export interface AnalyzeState {
  job: JobRow | null
  progress: Progress | null
  running: boolean
  outcome: Outcome | null
  /** onEnd 가 true 를 돌려주면 그 화면이 결과를 보여준 것이라 표시줄에는 띄우지 않는다 */
  start: (input: StartInput, onEnd: (o: Outcome) => boolean) => Promise<void>
  cancel: () => Promise<void>
  dismiss: () => void
}

// db 모드에는 AnalyzeProvider 가 없다. 그때 쓰는 빈 상태
const IDLE: AnalyzeState = {
  job: null,
  progress: null,
  running: false,
  outcome: null,
  start: async () => undefined,
  cancel: async () => undefined,
  dismiss: () => undefined,
}

export const AnalyzeContext = createContext<AnalyzeState>(IDLE)

export const useAnalyzeState = (): AnalyzeState => useContext(AnalyzeContext)
