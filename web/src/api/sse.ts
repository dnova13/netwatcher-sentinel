// POST 로 여는 SSE 를 읽는다. 브라우저 EventSource 는 GET 만 되므로 fetch 스트림을 직접 해석한다.

export interface SSEEvent {
  event: string
  data: unknown
}

/** 받은 조각을 차례로 넣으면 완성된 이벤트를 돌려준다 (조각이 이벤트 중간에서 끊겨도 된다). */
export function createSSEParser(): (chunk: string) => SSEEvent[] {
  let buffer = ''
  return (chunk) => {
    buffer += chunk.replace(/\r\n/g, '\n')
    const events: SSEEvent[] = []
    let sep = buffer.indexOf('\n\n')
    while (sep !== -1) {
      const block = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      let event = 'message'
      const data: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
      }
      if (data.length) {
        const raw = data.join('\n')
        let parsed: unknown = raw
        try {
          parsed = JSON.parse(raw)
        } catch {
          // JSON 이 아니면 문자열 그대로
        }
        events.push({ event, data: parsed })
      }
      sep = buffer.indexOf('\n\n')
    }
    return events
  }
}

export async function* readSSE(res: Response): AsyncGenerator<SSEEvent> {
  if (!res.body) return
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  const parse = createSSEParser()
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    yield* parse(value)
  }
  yield* parse('\n\n')
}
