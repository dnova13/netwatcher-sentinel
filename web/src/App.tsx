import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'
import { apiJson, refreshAccessToken, setAccessToken, setLoggedOutHandler } from './api/http'
import { AppContext, type AppState, type User } from './app/context'
import { dbSource } from './data/dbSource'
import { localSource } from './data/localSource'
import { db } from './local/db'
import { Home } from './pages/Home'
import { CandidatePage } from './pages/CandidatePage'
import { LegalPage } from './pages/LegalPage'
import { Login } from './pages/Login'
import { SitePage } from './pages/SitePage'
import type { AppConfig } from './types'

export default function App() {
  const config = useQuery({
    queryKey: ['config'],
    queryFn: () => apiJson<AppConfig>('/config'),
    staleTime: Infinity,
    retry: 1,
  })
  if (config.isPending) return <p className="center muted">불러오는 중…</p>
  if (config.error) {
    return (
      <p className="center error">
        서버에 연결할 수 없습니다. 백엔드(uvicorn)가 실행 중인지 확인하세요.
      </p>
    )
  }
  return <Session config={config.data} />
}

function Session({ config }: { config: AppConfig }) {
  const qc = useQueryClient()
  const [user, setUser] = useState<User | null>(null)
  const [restoring, setRestoring] = useState(config.auth_required)

  // db 모드: 갱신 토큰 쿠키가 살아 있으면 로그인 상태를 되살린다
  useEffect(() => {
    if (!config.auth_required) return
    setLoggedOutHandler(() => setUser(null))
    ;(async () => {
      if (await refreshAccessToken()) {
        try {
          setUser(await apiJson<User>('/auth/me'))
        } catch {
          setUser(null)
        }
      }
      setRestoring(false)
    })()
  }, [config.auth_required])

  const state = useMemo<AppState>(
    () => ({
      config,
      source: config.storage_mode === 'db' ? dbSource : localSource(db),
      user,
      logout: async () => {
        await apiJson('/auth/logout', { method: 'POST' }).catch(() => undefined)
        setAccessToken(null)
        qc.clear()
        setUser(null)
      },
    }),
    [config, user, qc],
  )

  if (restoring) return <p className="center muted">불러오는 중…</p>
  if (config.auth_required && !user) {
    return <Login allowSignup={config.allow_signup} onLogin={setUser} />
  }

  return (
    <AppContext.Provider value={state}>
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink to="/" className="brand">netwatcher-sentinel</NavLink>
          <nav>
            <NavLink to="/" end>사이트</NavLink>
            <NavLink to="/legal">법적 검토</NavLink>
          </nav>
          <div className="topbar-right small">
            {config.storage_mode === 'db' ? (
              <>
                <span className="badge" title="분석 결과가 서버에 계정별로 저장됩니다">서버 저장</span>
                <span>{user?.username}</span>
                <button type="button" className="link-button" onClick={state.logout}>로그아웃</button>
              </>
            ) : (
              <span className="badge" title="분석 결과가 이 브라우저(IndexedDB)에만 저장됩니다">이 브라우저에 저장</span>
            )}
          </div>
        </div>
      </header>
      <main className="page">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/sites/:id" element={<SitePage />} />
          <Route path="/legal" element={<LegalPage />} />
          <Route path="/legal/:id" element={<CandidatePage />} />
          <Route path="*" element={<p className="muted">없는 화면입니다.</p>} />
        </Routes>
      </main>
    </AppContext.Provider>
  )
}
