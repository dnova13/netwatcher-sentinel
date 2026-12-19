import { createContext, useContext } from 'react'
import type { DataSource } from '../data/source'
import type { AppConfig } from '../types'

export interface User {
  id: number
  username: string
  role: string
}

export interface AppState {
  config: AppConfig
  source: DataSource
  user: User | null
  logout: () => Promise<void>
}

export const AppContext = createContext<AppState | null>(null)

export function useApp(): AppState {
  const v = useContext(AppContext)
  if (!v) throw new Error('AppContext 가 없습니다')
  return v
}
