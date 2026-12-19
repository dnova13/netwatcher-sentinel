// 차트 색. 긍정·부정은 대비 색 쌍(파랑↔빨강), 중립은 회색 중간값 (색각 검증기 통과, 3단계 기록 참고)
import { useSyncExternalStore } from 'react'
import type { Polarity } from '../types'

export interface ChartTheme {
  surface: string
  ink: string
  inkSecondary: string
  grid: string
  axis: string
  polarity: Record<Polarity, string>
}

const LIGHT: ChartTheme = {
  surface: '#ffffff',
  ink: '#191919',
  inkSecondary: '#666666',
  grid: '#e7e7e7',
  axis: '#c2c2c2',
  polarity: { 긍정: '#257de0', 중립: '#b5b5b5', 부정: '#ec4647' },
}

const DARK: ChartTheme = {
  surface: '#191919',
  ink: '#efefef',
  inkSecondary: '#9c9c9c',
  grid: '#303030',
  axis: '#474747',
  polarity: { 긍정: '#338ced', 중립: '#4a4a4a', 부정: '#eb6263' },
}

const query = typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)') : null

function subscribe(cb: () => void): () => void {
  query?.addEventListener('change', cb)
  return () => query?.removeEventListener('change', cb)
}

export function useChartTheme(): ChartTheme {
  const dark = useSyncExternalStore(subscribe, () => query?.matches ?? false, () => false)
  return dark ? DARK : LIGHT
}
