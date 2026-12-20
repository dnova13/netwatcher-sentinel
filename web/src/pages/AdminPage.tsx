import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  adminLogin, adminLogout, deleteKey, getAdminStatus, getAi, getLocalModels, saveKey, setBudget,
  setLocalModel, setOnly, setOrder, testKey, testLocal,
  type AiSettings, type ModelChoice, type Provider, type TestResult,
} from '../api/admin'
import { ApiError } from '../api/http'

export function AdminPage() {
  const qc = useQueryClient()
  const status = useQuery({ queryKey: ['admin-status'], queryFn: getAdminStatus })
  const refresh = () => qc.invalidateQueries({ queryKey: ['admin-status'] })
  const logout = useMutation({
    mutationFn: adminLogout,
    onSuccess: () => {
      qc.removeQueries({ queryKey: ['admin-ai'] })
      return refresh()
    },
  })
  if (status.isPending) return <p className="center muted">불러오는 중…</p>
  if (status.error) return <p className="center error">{status.error.message}</p>
  if (!status.data.enabled) {
    return (
      <main className="login">
        <div className="card login-card">
          <h1>관리자 페이지</h1>
          <p className="notice">{status.data.reason}</p>
          <Link to="/">처음 화면으로</Link>
        </div>
      </main>
    )
  }
  if (!status.data.logged_in) return <AdminLogin onDone={refresh} />
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand">관리자 페이지</span>
          <nav><Link to="/">처음 화면으로</Link></nav>
          <div className="topbar-right small">
            <button type="button" className="link-button" onClick={() => logout.mutate()}>관리자 로그아웃</button>
          </div>
        </div>
      </header>
      <main className="page"><AiPanel onExpired={refresh} /></main>
    </>
  )
}

function AdminLogin({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState('')
  const login = useMutation({ mutationFn: () => adminLogin(password), onSuccess: onDone })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate()
  }
  return (
    <main className="login">
      <form className="card login-card" onSubmit={submit}>
        <h1>관리자 페이지</h1>
        <label>
          관리자 암호
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {login.error && <p className="error" role="alert">{login.error.message}</p>}
        <button type="submit" className="primary" disabled={login.isPending}>들어가기</button>
        <Link to="/" className="small">처음 화면으로</Link>
      </form>
    </main>
  )
}

function AiPanel({ onExpired }: { onExpired: () => void }) {
  const qc = useQueryClient()
  const ai = useQuery({
    queryKey: ['admin-ai'],
    queryFn: async () => {
      try {
        return await getAi()
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) onExpired() // 로그인 시간이 지남
        throw e
      }
    },
  })
  const put = (s: AiSettings) => qc.setQueryData(['admin-ai'], s)
  if (ai.error) return <p className="error">{ai.error.message}</p>
  if (!ai.data) return <p className="muted">불러오는 중…</p>
  return (
    <>
      <div>
        <h2>AI 설정</h2>
        <p className="muted small">바꾸면 다음 분류부터 바로 적용됩니다. 서버를 다시 켤 필요가 없습니다.</p>
      </div>
      <OnlyCard s={ai.data} onSaved={put} />
      <OrderCard key={ai.data.order.join('|')} s={ai.data} onSaved={put} />
      <LocalCard s={ai.data} onSaved={put} />
      <CloudCard s={ai.data} onSaved={put} />
    </>
  )
}

interface CardProps {
  s: AiSettings
  onSaved: (s: AiSettings) => void
}

const Result = ({ r }: { r: TestResult }) => (
  <p className={r.ok ? 'notice' : 'error'} role="status">{r.message}</p>
)

const aiName = (s: AiSettings, c: ModelChoice) =>
  c.provider === 'ollama' ? '로컬 AI' : (s.providers.find((p) => p.id === c.provider)?.name ?? c.provider)

/** 성능 시험용: AI 하나만 골라 쓴다 */
function OnlyCard({ s, onSaved }: CardProps) {
  const save = useMutation({ mutationFn: setOnly, onSuccess: onSaved })
  const option = (id: string | null, label: ReactNode, problem: string | null = null) => (
    <li key={id ?? 'order'}>
      <label className="only-option">
        <input
          type="radio" name="only" checked={s.only === id} disabled={save.isPending || !!problem}
          onChange={() => save.mutate(id)}
        />
        <span className="order-name">{label}{problem && <span className="flag">{problem}</span>}</span>
      </label>
    </li>
  )
  return (
    <section className="card">
      <h3>쓰는 방법</h3>
      <p className="muted small">
        고르면 바로 저장되고 다음 분석부터 적용됩니다. 하나만 고르면 다른 AI 로 넘어가지 않습니다. 1분 한도에 걸리면
        기다렸다가 계속하고, 하루 한도를 다 쓰면 거기서 멈춥니다.
      </p>
      <ul className="order-list" role="radiogroup" aria-label="쓰는 방법">
        {option(null, <><strong>순위대로 쓰기</strong> <span className="muted small">아래 순서대로, 안 되면 다음 AI</span></>)}
        {s.choices.map((c) =>
          option(
            c.id,
            <>
              <strong>{aiName(s, c)}만 쓰기</strong> <span className="muted small break">{c.model}</span>
              {c.paid && <span className="tag">유료</span>}
            </>,
            c.problem,
          ),
        )}
      </ul>
      {save.error && <p className="error" role="alert">{save.error.message}</p>}
    </section>
  )
}

function OrderCard({ s, onSaved }: CardProps) {
  const [order, setLocal] = useState(s.order)
  const save = useMutation({ mutationFn: () => setOrder(order), onSuccess: onSaved })
  const title = (c: ModelChoice) => aiName(s, c)
  const byId = new Map(s.choices.map((c) => [c.id, c]))
  const rest = s.choices.filter((c) => !order.includes(c.id))
  const move = (i: number, d: number) => {
    const next = [...order]
    ;[next[i], next[i + d]] = [next[i + d], next[i]]
    setLocal(next)
  }
  const changed = order.join('|') !== s.order.join('|')
  const info = (c: ModelChoice) => (
    <span className="order-name">
      <strong>{title(c)}</strong> <span className="muted small break">{c.model}</span>
      {c.paid && <span className="tag">유료</span>}
      {c.problem && <span className="flag">{c.problem}, 건너뜀</span>}
    </span>
  )
  return (
    <section className="card">
      <h3>쓰는 순서</h3>
      {s.only && <p className="notice">지금은 AI 하나만 쓰고 있어 이 순서를 쓰지 않습니다.</p>}
      <p className="muted small">맨 위 AI 를 먼저 쓰고, 한도를 넘거나 응답이 없으면 다음 AI 로 넘어갑니다.</p>
      <ol className="order-list">
        {order.map((id, i) => {
          const c = byId.get(id)
          return c && (
            <li key={id}>
              {info(c)}
              <span className="actions">
                <button type="button" aria-label={`${title(c)} ${c.model} 위로`} disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
                <button type="button" aria-label={`${title(c)} ${c.model} 아래로`} disabled={i === order.length - 1} onClick={() => move(i, 1)}>↓</button>
                <button type="button" disabled={order.length === 1} onClick={() => setLocal(order.filter((x) => x !== id))}>빼기</button>
              </span>
            </li>
          )
        })}
      </ol>
      {rest.length > 0 && (
        <>
          <h4>쓰지 않는 AI</h4>
          <ul className="order-list">
            {rest.map((c) => (
              <li key={c.id}>{info(c)}<button type="button" onClick={() => setLocal([...order, c.id])}>넣기</button></li>
            ))}
          </ul>
        </>
      )}
      <div className="actions">
        <button type="button" className="primary" disabled={!changed || save.isPending} onClick={() => save.mutate()}>순서 저장</button>
        {changed && <button type="button" onClick={() => setLocal(s.order)}>되돌리기</button>}
      </div>
      {save.error && <p className="error" role="alert">{save.error.message}</p>}
    </section>
  )
}

function LocalCard({ s, onSaved }: CardProps) {
  const models = useQuery({ queryKey: ['admin-local-models'], queryFn: getLocalModels, enabled: s.local_configured, retry: false })
  const [picked, setPicked] = useState('')
  const model = picked || s.local_model
  const save = useMutation({
    mutationFn: (m: string | null) => setLocalModel(m),
    onSuccess: (r) => {
      setPicked('')
      onSaved(r)
    },
  })
  const test = useMutation({ mutationFn: () => testLocal(model) })
  const installed = models.data?.some((m) => m.name === s.local_model)
  return (
    <section className="card">
      <h3>로컬 AI</h3>
      <p className="muted small">
        Ollama 서버에 설치된 모델 중에서 고릅니다. 서버 주소는 .env 의 OLLAMA_BASE_URL 에 있습니다.
      </p>
      {!s.local_configured ? (
        <p className="notice">.env 의 OLLAMA_BASE_URL 에 서버 주소를 넣고 서버를 다시 켜면 쓸 수 있습니다.</p>
      ) : (
        <>
          <p>
            지금 쓰는 모델: <strong>{s.local_model}</strong>{' '}
            <span className="muted small">({s.local_source === 'admin' ? '여기서 고름' : '.env 기본값'})</span>
          </p>
          {models.error && <p className="error" role="alert">{models.error.message}</p>}
          {models.isLoading && <p className="muted small">모델 목록을 불러오는 중…</p>}
          {models.data && !installed && <p className="error">지금 쓰는 모델이 서버에 설치되어 있지 않습니다. 다른 모델을 고르세요.</p>}
          {models.data && (
            <div className="actions">
              <select aria-label="로컬 AI 모델" value={model} onChange={(e) => { setPicked(e.target.value); test.reset() }}>
                {!installed && <option value={s.local_model}>{s.local_model} (설치 안 됨)</option>}
                {models.data.map((m) => <option key={m.name} value={m.name}>{m.name} ({m.size_gb}GB)</option>)}
              </select>
              <button type="button" className="primary" disabled={model === s.local_model || save.isPending} onClick={() => save.mutate(model)}>이 모델 쓰기</button>
              <button type="button" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? '시험 중… (최대 3분)' : '시험해 보기'}</button>
              {s.local_source === 'admin' && (
                <button type="button" className="link-button" disabled={save.isPending} onClick={() => save.mutate(null)}>.env 값으로 되돌리기</button>
              )}
            </div>
          )}
          {test.data && <Result r={test.data} />}
          {(save.error ?? test.error) && <p className="error" role="alert">{(save.error ?? test.error)?.message}</p>}
        </>
      )}
    </section>
  )
}

function CloudCard({ s, onSaved }: CardProps) {
  return (
    <section className="card">
      <h3>클라우드 AI</h3>
      <p className="muted small">
        키를 넣으면 그 AI 를 쓸 수 있습니다. 키는 암호화해서 저장하고 끝 4자리만 보여 줍니다.
        여기에 키가 없으면 .env 의 키를 씁니다.
      </p>
      {s.providers.map((p) => <ProviderRow key={p.id} p={p} onSaved={onSaved} />)}
      <Budget key={s.daily_paid_usd} usd={s.daily_paid_usd} onSaved={onSaved} />
    </section>
  )
}

const USE: Record<string, string> = {
  groq: '무료. 기본으로 쓰는 AI 이며, 애매한 글을 여러 모델이 볼 때도 참여합니다.',
  zai: '무료. Groq 한도를 넘었을 때 씁니다.',
  openrouter: '무료 모델만 씁니다. 애매한 글을 다른 모델에 다시 물어볼 때 씁니다.',
  openai: '유료. 키를 넣으면 순서 맨 뒤에 붙습니다.',
  anthropic: '유료. 키를 넣으면 순서 맨 뒤에 붙고, 법적 검토로 올릴 글을 한 번 더 확인합니다.',
}

function ProviderRow({ p, onSaved }: { p: Provider; onSaved: (s: AiSettings) => void }) {
  const [key, setKey] = useState('')
  const test = useMutation({ mutationFn: () => testKey(p.id) })
  const save = useMutation({
    mutationFn: () => saveKey(p.id, key),
    onSuccess: (r) => {
      setKey('')
      onSaved(r)
      test.mutate() // 저장하면 바로 맞는 키인지 확인한다
    },
  })
  const remove = useMutation({
    mutationFn: () => deleteKey(p.id),
    onSuccess: (r) => {
      test.reset()
      onSaved(r)
    },
  })
  const error = save.error ?? remove.error ?? test.error
  return (
    <form className="provider" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div>
        <strong>{p.name}</strong>{' '}
        <span className="muted small">
          {p.key_source ? `키 있음${p.key_tail && ` (…${p.key_tail})`}, ${p.key_source === 'admin' ? '여기서 넣음' : '.env'}` : '키 없음'}
        </span>
        <p className="muted small">{USE[p.id]}</p>
      </div>
      {p.unreadable && <p className="error small">저장한 키를 풀 수 없습니다(JWT_SECRET 이 바뀜). 다시 넣어 주세요.</p>}
      <div className="actions">
        <input
          type="password" autoComplete="off" aria-label={`${p.name} API 키`} value={key}
          placeholder={p.key_source ? '새 키로 바꾸려면 붙여 넣으세요' : 'API 키를 붙여 넣으세요'}
          onChange={(e) => setKey(e.target.value)}
        />
        <button type="submit" className="primary" disabled={!key.trim() || save.isPending}>저장</button>
        <button type="button" disabled={!p.key_source || test.isPending} onClick={() => test.mutate()}>{test.isPending ? '확인 중…' : '키 확인'}</button>
        {(p.key_source === 'admin' || p.unreadable) && (
          <button type="button" disabled={remove.isPending} onClick={() => remove.mutate()}>지우기</button>
        )}
      </div>
      {test.data && <Result r={test.data} />}
      {error && <p className="error" role="alert">{error.message}</p>}
    </form>
  )
}

function Budget({ usd, onSaved }: { usd: number; onSaved: (s: AiSettings) => void }) {
  const [value, setValue] = useState(String(usd))
  const n = Number(value)
  const valid = value.trim() !== '' && n >= 0 && n <= 100
  const save = useMutation({ mutationFn: () => setBudget(n), onSuccess: onSaved })
  return (
    <form className="provider" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div>
        <strong>유료 AI 하루 비용 한도</strong>
        <p className="muted small">OpenAI 와 Claude 를 합친 금액입니다. 넘으면 그날은 더 쓰지 않습니다. 0 이면 유료 AI 를 쓰지 않습니다.</p>
      </div>
      <div className="actions">
        <input type="number" min={0} max={100} step="any" aria-label="하루 비용 한도(달러)" value={value} onChange={(e) => setValue(e.target.value)} />
        <span>달러</span>
        <button type="submit" className="primary" disabled={!valid || n === usd || save.isPending}>저장</button>
      </div>
      {save.error && <p className="error" role="alert">{save.error.message}</p>}
    </form>
  )
}
