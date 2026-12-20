const DATE_TIME = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})

export function fmtDateTime(iso: string | null | undefined): string {
  return iso ? DATE_TIME.format(new Date(iso)) : '-'
}

export function fmtNum(n: number): string {
  return n.toLocaleString('ko-KR')
}

export function fmtPct(ratio: number, digits = 0): string {
  return `${(ratio * 100).toFixed(digits)}%`
}

export function platformLabel(p: string): string {
  const map: Record<string, string> = {
    youtube: '유튜브',
    naver: '네이버 뉴스',
    daum: '다음 뉴스',
    dc: 'DC인사이드',
    ruliweb: '루리웹',
    fmkorea: '에펨코리아',
    generic: '기타 사이트',
    manual: '직접 붙여넣기',
  }
  return map[p] ?? p
}

/** 짧은 날짜 (MM.DD) */
export function fmtDay(day: string): string {
  const [, m, d] = day.split('-')
  return `${m}.${d}`
}

const SHORT = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

/** 짧은 날짜·시각 (MM.DD HH:mm) */
export function fmtShort(iso: string): string {
  const p = Object.fromEntries(SHORT.formatToParts(new Date(iso)).map((x) => [x.type, x.value]))
  return `${p.month}.${p.day} ${p.hour}:${p.minute}`
}

const PROVIDER_NAMES: Record<string, string> = {
  groq: 'Groq', zai: 'Z.ai', openrouter: 'OpenRouter', openai: 'OpenAI', anthropic: 'Claude', ollama: '로컬',
}

/** 'groq:openai/gpt-oss-120b' → 'Groq gpt-oss-120b' */
export function modelLabel(ref: string): string {
  const i = ref.indexOf(':')
  const provider = ref.slice(0, i)
  return `${PROVIDER_NAMES[provider] ?? provider} ${ref.slice(i + 1).split('/').at(-1)}`
}
