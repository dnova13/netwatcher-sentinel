// local 모드 분석 실행 상태 (진행률, 오류, 취소)
import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { AnalyzeFailed, runAnalysis, type AnalyzeResult, type Progress } from '../local/analyze'

export function useAnalyze() {
  const qc = useQueryClient()
  const [progress, setProgress] = useState<Progress | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  async function start(url: string): Promise<AnalyzeResult | null> {
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setError(null)
    setNotice(null)
    setProgress({ stage: 'collect', done: 0, total: 0 })
    try {
      const result = await runAnalysis(url, setProgress, ctrl.signal)
      await qc.invalidateQueries()
      if (result.done.stopped === 'budget') {
        setNotice('오늘 무료 분류 한도에 걸려 일부만 분석했습니다. 내일 다시 분석하면 나머지까지 봅니다.')
      } else if (result.done.stopped === 'rate_limited') {
        setNotice('분류 서버가 혼잡해 일부만 분석했습니다. 잠시 후 다시 분석하세요.')
      }
      return result
    } catch (e) {
      setError(e instanceof AnalyzeFailed ? e.message : String(e))
      return null
    } finally {
      setProgress(null)
      abortRef.current = null
    }
  }

  function cancel() {
    abortRef.current?.abort()
  }

  return { start, cancel, progress, error, notice, running: progress !== null }
}

export function progressText(p: Progress): string {
  switch (p.stage) {
    case 'collect':
      return p.done ? `수집 중… ${p.done.toLocaleString('ko-KR')}건` : '수집 중…'
    case 'classify':
      return `분류 중… ${p.done.toLocaleString('ko-KR')} / ${p.total.toLocaleString('ko-KR')}건`
    case 'waiting':
      return `분류 서버 한도로 ${p.waitSeconds ?? ''}초 기다리는 중…`
    case 'saving':
      return '이 브라우저에 저장 중…'
  }
}
