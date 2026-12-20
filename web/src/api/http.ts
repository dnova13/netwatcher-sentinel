// API 호출. 액세스 토큰은 메모리에만 두고, 만료(401)되면 httpOnly 쿠키의 갱신 토큰으로 한 번 다시 받는다.

export const API = '/api/v1'

let accessToken: string | null = null
let refreshing: Promise<boolean> | null = null
let onLoggedOut: (() => void) | null = null

export function setAccessToken(token: string | null): void {
  accessToken = token
}

export function hasAccessToken(): boolean {
  return accessToken !== null
}

export function setLoggedOutHandler(fn: () => void): void {
  onLoggedOut = fn
}

export class ApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

async function toError(res: Response): Promise<ApiError> {
  let code = 'HTTP_' + res.status
  let message = `요청이 실패했습니다 (${res.status})`
  try {
    const body = await res.json()
    if (body.code) code = body.code
    if (typeof body.message === 'string') message = body.message
    else if (typeof body.detail === 'string') message = body.detail
    else if (Array.isArray(body.detail)) message = '입력 값을 확인하세요.'
  } catch {
    // 본문이 JSON 이 아니면 기본 메시지
  }
  return new ApiError(res.status, code, message)
}

/** 갱신 토큰 쿠키로 새 액세스 토큰을 받는다. 동시에 여러 요청이 401 을 받아도 한 번만 호출한다. */
export function refreshAccessToken(): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      const res = await fetch(`${API}/auth/refresh`, { method: 'POST', credentials: 'same-origin' })
      if (!res.ok) return false
      setAccessToken((await res.json()).access_token)
      return true
    } catch {
      return false
    } finally {
      refreshing = null
    }
  })()
  return refreshing
}

export async function apiFetch(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const headers = new Headers(init.headers)
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  // FormData(파일 업로드)는 브라우저가 경계값을 넣은 Content-Type 을 직접 단다
  if (typeof init.body === 'string' && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  const res = await fetch(`${API}${path}`, { ...init, headers, credentials: 'same-origin' })
  // 관리자 페이지는 별도 쿠키를 쓰므로 일반 로그인을 되살리거나 풀지 않는다
  if (res.status === 401 && retry && !path.startsWith('/auth/') && !path.startsWith('/admin/')) {
    if (await refreshAccessToken()) return apiFetch(path, init, false)
    setAccessToken(null)
    onLoggedOut?.()
  }
  if (!res.ok) throw await toError(res)
  return res
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await apiFetch(path, init)
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}
