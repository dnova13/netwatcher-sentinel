// 분석 상태를 앱 전체에서 들고 있는다. 메뉴를 옮겨도 사라지지 않고, 새로고침하면 하던 작업에 다시 연결한다.
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { AnalyzeFailed, cancelJob, followJob, startLink, startPaste, startRejudge, stoppedWhy, type AnalyzeResult, type Progress } from '../local/analyze'
import { db, type JobRow } from '../local/db'
import { AnalyzeContext, type AnalyzeState, type Outcome } from './analyzeContext'

type OnEnd = (o: Outcome) => boolean

export function AnalyzeProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient()
  const [job, setJob] = useState<JobRow | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const busy = useRef(false) // 두 번 눌러도 하나만 돈다
  const cancelled = useRef<string | null>(null)

  const follow = useCallback(
    async (row: JobRow, onEnd?: OnEnd) => {
      const base: Outcome = { url: row.url, title: row.title, result: null, failure: null, error: null, notice: null }
      let end: Outcome | null
      setJob(row)
      try {
        const result = await followJob(db, row, setProgress)
        // null: 취소했거나 다른 창이 먼저 저장했다
        end = result && { ...base, result, notice: stoppedNotice(result) }
      } catch (e) {
        end = { ...base, ...describe(e) }
      }
      await qc.invalidateQueries()
      busy.current = false
      setJob(null)
      setProgress(null)
      if (end && cancelled.current !== row.id && !onEnd?.(end)) setOutcome(end)
    },
    [qc],
  )

  // 새로고침하거나 다시 열었을 때: 남아 있는 작업에 다시 연결한다
  useEffect(() => {
    if (busy.current) return
    busy.current = true
    void (async () => {
      const row = await db.jobs.orderBy('startedAt').first().catch(() => undefined)
      if (row) await follow(row)
      else busy.current = false
    })()
  }, [follow])

  const state = useMemo<AnalyzeState>(
    () => ({
      job,
      progress,
      running: progress !== null || job !== null,
      outcome,
      start: async (input, onEnd) => {
        if (busy.current) return
        busy.current = true
        setOutcome(null)
        setProgress({ stage: typeof input === 'string' ? 'collect' : 'classify', done: 0, total: 0 })
        // 다른 창에서 하던 분석이 있으면 새로 시작하지 않고 그것을 보여준다
        let row: JobRow
        try {
          const running = await db.jobs.orderBy('startedAt').first()
          if (running) return await follow(running)
          row = await (typeof input === 'string'
            ? startLink(db, input)
            : 'rejudge' in input
              ? startRejudge(db, input.rejudge)
              : startPaste(db, input))
        } catch (e) {
          busy.current = false
          setProgress(null)
          const url = typeof input === 'string' ? input : input.url
          const end: Outcome = { url, title: null, result: null, failure: null, error: null, notice: null, ...describe(e) }
          if (!onEnd(end)) setOutcome(end)
          return
        }
        await follow(row, onEnd)
      },
      cancel: async () => {
        if (!job) return
        cancelled.current = job.id
        const reached = await cancelJob(db, job)
        setOutcome({
          url: job.url,
          title: job.title,
          result: null,
          failure: null,
          error: null,
          notice: reached
            ? '분석을 취소했습니다.'
            : '분석을 취소했습니다. 서버에 연결되지 않아 서버 쪽 작업은 계속될 수 있습니다.',
        })
      },
      dismiss: () => setOutcome(null),
    }),
    [job, progress, outcome, follow],
  )

  return <AnalyzeContext.Provider value={state}>{children}</AnalyzeContext.Provider>
}

function stoppedNotice({ done }: AnalyzeResult): string | null {
  return done.stopped && `${stoppedWhy(done)} 일부만 분석했습니다. 나중에 다시 분석하면 나머지까지 봅니다.`
}

function describe(e: unknown): Partial<Outcome> {
  if (e instanceof AnalyzeFailed) {
    return e.reason ? { failure: { reason: e.reason, message: e.message } } : { error: e.message }
  }
  return { error: `결과를 이 브라우저에 저장하지 못했습니다. 새로고침하면 다시 시도합니다. (${String(e)})` }
}
