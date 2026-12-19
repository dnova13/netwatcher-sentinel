// local 모드 분석 실행: 서버 SSE 를 읽어 진행 상황을 알리고, 끝나면 IndexedDB 에 저장한다.
import { API } from '../api/http'
import { readSSE } from '../api/sse'
import { db } from './db'
import { saveAnalysis, type AnalyzeDone, type AnalyzeItem, type AnalyzeMeta } from './save'

export interface Progress {
  stage: 'collect' | 'classify' | 'waiting' | 'saving'
  done: number
  total: number
  waitSeconds?: number
}

export class AnalyzeFailed extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

export interface AnalyzeResult {
  siteId: number
  done: AnalyzeDone
}

export async function runAnalysis(
  url: string,
  onProgress: (p: Progress) => void,
  signal?: AbortSignal,
): Promise<AnalyzeResult> {
  let res: Response
  try {
    res = await fetch(`${API}/analyze/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
      signal,
    })
  } catch (e) {
    if (signal?.aborted) throw new AnalyzeFailed('ABORTED', '분석을 취소했습니다.')
    throw new AnalyzeFailed('NETWORK', `서버에 연결할 수 없습니다. (${String(e)})`)
  }
  if (!res.ok) {
    const msg = res.status === 422 ? '링크 형식을 확인하세요.' : `요청이 실패했습니다 (${res.status})`
    throw new AnalyzeFailed('HTTP_' + res.status, msg)
  }

  let meta: AnalyzeMeta | null = null
  const items: AnalyzeItem[] = []
  for await (const { event, data } of readSSE(res)) {
    if (event === 'progress') {
      const d = data as { stage: string; done?: number; total?: number; seconds?: number }
      if (d.stage === 'waiting') {
        onProgress({ stage: 'waiting', done: items.length, total: meta?.total ?? 0, waitSeconds: d.seconds })
      } else {
        onProgress({
          stage: d.stage === 'collect' ? 'collect' : 'classify',
          done: d.done ?? 0,
          total: d.total ?? 0,
        })
      }
    } else if (event === 'meta') {
      meta = data as AnalyzeMeta
      onProgress({ stage: 'classify', done: 0, total: meta.total })
    } else if (event === 'items') {
      items.push(...(data as AnalyzeItem[]))
    } else if (event === 'error') {
      const d = data as { code: string; message: string }
      throw new AnalyzeFailed(d.code, d.message)
    } else if (event === 'done') {
      if (!meta) throw new AnalyzeFailed('PROTOCOL', '서버 응답 순서가 올바르지 않습니다.')
      onProgress({ stage: 'saving', done: items.length, total: meta.total })
      const done = data as AnalyzeDone
      const siteId = await saveAnalysis(db, meta, items, done)
      return { siteId, done }
    }
  }
  throw new AnalyzeFailed('INCOMPLETE', '분석이 끝나기 전에 연결이 끊겼습니다. 다시 시도하세요.')
}
