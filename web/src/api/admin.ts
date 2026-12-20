// 관리자 페이지 API (두 모드 공통). 로그인 상태는 httpOnly 쿠키로 유지된다
import { apiJson } from './http'

const send = <T>(method: string, path: string, body?: unknown) =>
  apiJson<T>(`/admin${path}`, { method, body: body === undefined ? undefined : JSON.stringify(body) })

export interface AdminStatus {
  enabled: boolean
  reason: string | null
  logged_in: boolean
}

export interface Provider {
  id: string
  name: string
  paid: boolean
  key_source: 'admin' | 'env' | null
  key_tail: string
  unreadable: boolean
}

export interface ModelChoice {
  id: string
  provider: string
  model: string
  paid: boolean
  problem: string | null
}

export interface AiSettings {
  local_model: string
  local_source: 'admin' | 'env'
  local_configured: boolean
  providers: Provider[]
  order: string[]
  only: string | null
  choices: ModelChoice[]
  daily_paid_usd: number
}

export interface TestResult {
  ok: boolean
  message: string
}

export const getAdminStatus = () => send<AdminStatus>('GET', '/status')
export const adminLogin = (password: string) => send<void>('POST', '/login', { password })
export const adminLogout = () => send<void>('POST', '/logout')

export const getAi = () => send<AiSettings>('GET', '/ai')
export const getLocalModels = () => send<{ name: string; size_gb: number }[]>('GET', '/ai/local/models')
export const setLocalModel = (model: string | null) => send<AiSettings>('PUT', '/ai/local', { model })
export const testLocal = (model: string) => send<TestResult>('POST', '/ai/local/test', { model })
export const saveKey = (id: string, key: string) => send<AiSettings>('PUT', `/ai/keys/${id}`, { key })
export const deleteKey = (id: string) => send<AiSettings>('DELETE', `/ai/keys/${id}`)
export const testKey = (id: string) => send<TestResult>('POST', `/ai/keys/${id}/test`)
export const setOrder = (order: string[]) => send<AiSettings>('PUT', '/ai/order', { order })
export const setOnly = (model: string | null) => send<AiSettings>('PUT', '/ai/only', { model })
export const setBudget = (daily_paid_usd: number) => send<AiSettings>('PUT', '/ai/budget', { daily_paid_usd })
