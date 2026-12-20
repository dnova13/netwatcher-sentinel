import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { apiJson, refreshAccessToken, setAccessToken, setLoggedOutHandler } from './api/http'
import { AnalyzeProvider } from './app/AnalyzeProvider'
import { AppContext, type AppState, type User } from './app/context'
import { AnalyzeStatus } from './components/AnalyzeStatus'
import { dbSource } from './data/dbSource'
import { localSource } from './data/localSource'
import { db } from './local/db'
import { AdminPage } from './pages/AdminPage'
import { Home, SiteList } from './pages/Home'
import { CandidatePage } from './pages/CandidatePage'
import { LegalPage } from './pages/LegalPage'
import { Login } from './pages/Login'
import { PastePage } from './pages/PastePage'
import { QualityPage } from './pages/QualityPage'
import { ReviewPage } from './pages/ReviewPage'
import { SitePage } from './pages/SitePage'
import type { AppConfig } from './types'

export default function App() {
  const { pathname } = useLocation()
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
  // 관리자 페이지는 일반 로그인과 별개다. 메뉴에는 없고 주소로만 연다 (허용한 IP 만)
  if (pathname === '/admin') return <AdminPage />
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

  const isLocal = config.storage_mode === 'local'
  const body = (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink to="/" className="brand">netwatcher-sentinel</NavLink>
          <nav>
            <NavLink to="/" end>{isLocal ? '링크 입력' : '사이트'}</NavLink>
            {isLocal && <NavLink to="/sites">분석</NavLink>}
            {config.storage_mode === 'db' && <NavLink to="/paste">직접 붙여넣기</NavLink>}
            {config.storage_mode === 'db' && <NavLink to="/review">사람 검토</NavLink>}
            <NavLink to="/legal">법적 검토</NavLink>
            {config.storage_mode === 'db' && <NavLink to="/quality">모델 품질</NavLink>}
          </nav>
          {config.storage_mode === 'db' && (
            <div className="topbar-right small">
              <span className="badge" title="분석 결과가 서버에 계정별로 저장됩니다">서버 저장</span>
              <span>{user?.username}</span>
              <button type="button" className="link-button" onClick={state.logout}>로그아웃</button>
            </div>
          )}
        </div>
      </header>
      <main className="page">
        {isLocal && <AnalyzeStatus />}
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/sites" element={<SiteList />} />
          <Route path="/sites/:id" element={<SitePage />} />
          <Route path="/legal" element={<LegalPage />} />
          <Route path="/legal/:id" element={<CandidatePage />} />
          <Route path="/paste" element={<PastePage />} />
          <Route path="/review" element={<ReviewPage />} />
          <Route path="/quality" element={<QualityPage />} />
          <Route path="*" element={<p className="muted">없는 화면입니다.</p>} />
        </Routes>
      </main>
    </>
  )
  return (
    <AppContext.Provider value={state}>
      {isLocal ? <AnalyzeProvider>{body}</AnalyzeProvider> : body}
    </AppContext.Provider>
  )
}
