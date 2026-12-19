import { useState, type FormEvent } from 'react'
import { ApiError, apiJson, setAccessToken } from '../api/http'
import type { User } from '../app/context'

interface Props {
  allowSignup: boolean
  onLogin: (user: User) => void
}

export function Login({ allowSignup, onLogin }: Props) {
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    const body = JSON.stringify({ username, password })
    try {
      if (mode === 'signup') await apiJson('/auth/signup', { method: 'POST', body })
      const tok = await apiJson<{ access_token: string }>('/auth/login', { method: 'POST', body })
      setAccessToken(tok.access_token)
      onLogin(await apiJson<User>('/auth/me'))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '서버에 연결할 수 없습니다.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login">
      <form className="card login-card" onSubmit={submit}>
        <h1>netwatcher-sentinel</h1>
        <p className="muted">{mode === 'login' ? '로그인' : '가입'} (분석 결과는 계정별로 따로 저장됩니다)</p>
        <label>
          아이디
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required minLength={3} />
        </label>
        <label>
          비밀번호
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            required
            minLength={8}
          />
        </label>
        {mode === 'signup' && <p className="muted small">아이디 3자 이상(영문·숫자·_.-), 비밀번호 8자 이상</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? '처리 중…' : mode === 'login' ? '로그인' : '가입하고 로그인'}
        </button>
        {allowSignup && (
          <button type="button" className="link-button" onClick={() => setMode(mode === 'login' ? 'signup' : 'login')}>
            {mode === 'login' ? '계정이 없으면 가입' : '이미 계정이 있으면 로그인'}
          </button>
        )}
      </form>
    </main>
  )
}
