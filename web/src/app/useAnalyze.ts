// 화면에서 분석을 시작하고, 그 화면이 남아 있으면 결과를 받는다. 실행은 AnalyzeProvider 가 맡는다.
import { useEffect, useRef, useState } from 'react'
import type { AnalyzeResult, Progress } from '../local/analyze'
import { useAnalyzeState, type Outcome, type StartInput } from './analyzeContext'

export function useAnalyze(onDone?: (r: AnalyzeResult) => void) {
  const shared = useAnalyzeState()
  const [last, setLast] = useState<Outcome | null>(null)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  function start(input: StartInput) {
    // 붙여넣는 동안에는 링크가 안 된 이유를 그대로 둔다
    setLast((old) => (typeof input !== 'string' && old?.failure ? { ...old, error: null, notice: null } : null))
    return shared.start(input, (end) => {
      if (!mounted.current) return false // 다른 화면으로 갔다. 표시줄이 알린다
      setLast(end)
      if (end.result && !end.result.done.stopped) onDone?.(end.result)
      return true
    })
  }

  return {
    start,
    /** 다른 링크를 넣으면 이전 오류와 안내를 지운다 */
    reset: () => setLast(null),
    running: shared.running,
    error: last?.error ?? null,
    failure: last?.failure ?? null,
    notice: last?.notice ?? null,
  }
}

export function progressText(p: Progress): string {
  switch (p.stage) {
    case 'collect':
      return p.done ? `수집 중… ${p.done.toLocaleString('ko-KR')}건` : '수집 중…'
    case 'classify':
      return p.total
        ? `분류 중… ${p.done.toLocaleString('ko-KR')} / ${p.total.toLocaleString('ko-KR')}건`
        : '분류 중…'
    case 'waiting':
      return `분류 서버 한도로 ${p.waitSeconds ?? ''}초 기다리는 중…`
    case 'saving':
      return '이 브라우저에 저장 중…'
    case 'reconnecting':
      return '서버에 다시 연결하는 중…'
  }
}
