// 항목 목록으로 감정 집계를 만드는 순수 함수 (local 모드 대시보드, 테스트 대상)
import type { DailyCount, Flagged, Item, Polarity, Summary } from '../types'

export function emptySummary(): Summary {
  return {
    total: 0,
    polarity: { 긍정: 0, 중립: 0, 부정: 0 },
    emotions: {},
    intensity: {},
    legalFlags: {},
  }
}

export function summarize(items: Pick<Item, 'classification' | 'deleted'>[]): Summary {
  const s = emptySummary()
  for (const it of items) {
    const c = it.classification
    if (!c || it.deleted) continue
    s.total += 1
    s.polarity[c.polarity] += 1
    for (const e of c.emotions) s.emotions[e] = (s.emotions[e] ?? 0) + 1
    const k = String(c.intensity)
    s.intensity[k] = (s.intensity[k] ?? 0) + 1
    if (c.legal_flag) s.legalFlags[c.legal_flag] = (s.legalFlags[c.legal_flag] ?? 0) + 1
  }
  return s
}

const KST = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Seoul',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})

/** 한국 시간 기준 날짜 (YYYY-MM-DD) */
export function kstDay(iso: string): string {
  return KST.format(new Date(iso))
}

/** 작성일(한국 시간)별 긍정·중립·부정 건수. 작성일이 없는 항목은 뺀다. */
export function dailyCounts(items: Item[]): DailyCount[] {
  const byDay = new Map<string, DailyCount>()
  for (const it of items) {
    const c = it.classification
    if (!c || !it.postedAt || it.deleted) continue
    const day = kstDay(it.postedAt)
    const d = byDay.get(day) ?? { day, 긍정: 0, 중립: 0, 부정: 0 }
    d[c.polarity as Polarity] += 1
    byDay.set(day, d)
  }
  return [...byDay.values()].sort((a, b) => a.day.localeCompare(b.day))
}

export function negativeRatio(polarity: Record<Polarity, number>): number {
  const total = polarity.긍정 + polarity.중립 + polarity.부정
  return total ? polarity.부정 / total : 0
}

/** 정렬된 [이름, 건수] (큰 순) */
export function sortedEntries(rec: Record<string, number>): [string, number][] {
  return Object.entries(rec).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
}

// ---- 내보내기 -------------------------------------------------------------------
const CSV_COLUMNS: [keyof Flagged, string][] = [
  ['legalFlag', '플래그'],
  ['legalReason', '사유'],
  ['body', '원문'],
  ['author', '작성자 표기'],
  ['authorId', '플랫폼 작성자 ID'],
  ['itemUrl', '댓글·글 링크'],
  ['siteUrl', '게시글·게시판 링크'],
  ['siteTitle', '제목'],
  ['platform', '플랫폼'],
  ['postedAt', '작성 시각'],
  ['collectedAt', '수집 시각'],
  ['confidence', '신뢰도'],
  ['deleted', '삭제됨'],
]

function csvCell(v: unknown): string {
  if (v === null || v === undefined) return ''
  const s = String(v)
  // 엑셀이 수식으로 해석하지 않도록 =,+,-,@ 로 시작하면 앞에 ' 를 붙인다
  const safe = /^[=+\-@]/.test(s) ? `'${s}` : s
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

/** 엑셀에서 한글이 깨지지 않도록 BOM 을 붙인 CSV */
export function toCSV(rows: Flagged[]): string {
  const head = CSV_COLUMNS.map(([, label]) => csvCell(label)).join(',')
  const body = rows.map((r) => CSV_COLUMNS.map(([k]) => csvCell(r[k])).join(','))
  return '﻿' + [head, ...body].join('\r\n')
}

/** 플랫폼별 댓글 직접 링크 (YouTube 는 lc 파라미터로 해당 댓글이 맨 위에 열린다) */
export function itemLink(platform: string, postUrl: string, externalId: string, url: string | null): string | null {
  if (url) return url
  if (platform === 'youtube') return `${postUrl}&lc=${encodeURIComponent(externalId)}`
  return null
}
