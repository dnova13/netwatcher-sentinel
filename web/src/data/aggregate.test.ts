import { describe, expect, it } from 'vitest'
import type { Flagged, Item } from '../types'
import { dailyCounts, itemLink, kstDay, negativeRatio, summarize, toCSV } from './aggregate'

function item(polarity: '긍정' | '부정' | '중립', postedAt: string | null, extra: Partial<Item> = {}): Item {
  return {
    key: Math.random().toString(),
    kind: 'comment',
    body: 'x',
    url: null,
    postedAt,
    deleted: false,
    classification: {
      polarity,
      primary: polarity === '중립' ? null : polarity === '긍정' ? '기쁨' : '분노',
      emotions: polarity === '중립' ? [] : [polarity === '긍정' ? '기쁨' : '분노'],
      intensity: polarity === '부정' ? 3 : 1,
      legal_flag: null,
      legal_reason: null,
      confidence: 0.9,
    },
    ...extra,
  }
}

describe('집계', () => {
  it('감정 분포, 세부 감정, 강도를 센다 (삭제·미분류 제외)', () => {
    const s = summarize([
      item('긍정', null),
      item('부정', null),
      item('부정', null),
      item('중립', null),
      item('부정', null, { deleted: true }),
      { ...item('긍정', null), classification: null },
    ])
    expect(s.total).toBe(4)
    expect(s.polarity).toEqual({ 긍정: 1, 중립: 1, 부정: 2 })
    expect(s.emotions).toEqual({ 기쁨: 1, 분노: 2 })
    expect(s.intensity).toEqual({ '1': 2, '3': 2 })
    expect(negativeRatio(s.polarity)).toBe(0.5)
  })

  it('날짜는 한국 시간 기준으로 묶는다', () => {
    // UTC 15:30 은 한국 시간 다음 날 00:30
    expect(kstDay('2026-12-18T15:30:00Z')).toBe('2026-12-19')
    const d = dailyCounts([
      item('긍정', '2026-12-18T15:30:00Z'),
      item('부정', '2026-12-19T01:00:00Z'),
      item('부정', '2026-12-17T01:00:00Z'),
      item('중립', null),
    ])
    expect(d).toEqual([
      { day: '2026-12-17', 긍정: 0, 중립: 0, 부정: 1 },
      { day: '2026-12-19', 긍정: 1, 중립: 0, 부정: 1 },
    ])
  })

  it('YouTube 댓글 링크를 만든다', () => {
    expect(itemLink('youtube', 'https://www.youtube.com/watch?v=abc', 'Ug1', null)).toBe(
      'https://www.youtube.com/watch?v=abc&lc=Ug1',
    )
    expect(itemLink('dc', 'https://x', '1', 'https://y')).toBe('https://y')
  })
})

describe('CSV 내보내기', () => {
  const row: Flagged = {
    key: '1',
    siteId: '1',
    siteTitle: '제목, "따옴표"',
    siteUrl: 'https://x',
    platform: 'youtube',
    kind: 'comment',
    body: '=HYPERLINK("bad")\n둘째 줄',
    itemUrl: null,
    author: '닉네임',
    authorId: null,
    postedAt: null,
    collectedAt: '2026-12-19T00:00:00Z',
    legalFlag: '모욕',
    legalReason: '경멸',
    confidence: 0.9,
    deleted: false,
  }

  it('BOM, 따옴표·줄바꿈 이스케이프, 수식 주입 방지', () => {
    const csv = toCSV([row])
    expect(csv.startsWith('﻿플래그,')).toBe(true)
    expect(csv).toContain(`"'=HYPERLINK(""bad"")\n둘째 줄"`)
    expect(csv).toContain('"제목, ""따옴표"""')
    expect(csv).toContain(',닉네임,')
  })
})
