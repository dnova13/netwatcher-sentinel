import { describe, expect, it } from 'vitest'
import { createSSEParser } from './sse'

describe('createSSEParser', () => {
  it('조각이 이벤트 중간에서 끊겨도 이어서 해석한다', () => {
    const parse = createSSEParser()
    expect(parse('event: meta\ndata: {"tot')).toEqual([])
    expect(parse('al": 3}\n\nevent: items\ndata: [1,2]\n\n')).toEqual([
      { event: 'meta', data: { total: 3 } },
      { event: 'items', data: [1, 2] },
    ])
  })

  it('CRLF 와 JSON 이 아닌 데이터도 처리한다', () => {
    const parse = createSSEParser()
    expect(parse('event: x\r\ndata: 안녕\r\n\r\n')).toEqual([{ event: 'x', data: '안녕' }])
  })
})
