"""관리자 페이지: 로그인, 로컬 AI 선택, 클라우드 키, 순서, 비용 한도 (외부 호출은 모두 가짜)."""

import asyncio
import json

import httpx
import pytest
import respx
from sqlalchemy import text

from app.core.config import settings
from app.services import admin_auth, ai_settings
from classifiers import factory
from classifiers.config import load_config, with_local_model
from classifiers.openai_compat import OpenAICompatClassifier
from tests.conftest import login as user_login

PW = "admin-pass-123"
API = "/api/v1/admin"
KEY = "sk-test-abcdefghijklmnop-WXYZ"
TAGS = {
    "models": [
        {"name": "qwen3.5:4b", "size": 3.3e9, "details": {"families": ["qwen35"]}},
        {"name": "qwen3:4b-instruct", "size": 2.5e9, "details": {"families": ["qwen3"]}},
        {"name": "bge-m3:latest", "size": 1.2e9, "details": {"families": ["bert"]}},
    ]
}


@pytest.fixture
def admin(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", PW)
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://ollama.test")
    assert client.post(f"{API}/login", json={"password": PW}).status_code == 204
    return client


def _run(fn):
    """TestClient 와 다른 이벤트 루프에서 DB 를 한 번 쓴다."""
    from app.db.engine import engine
    from app.db.session import AsyncSessionLocal

    async def main():
        await engine.dispose(close=False)
        async with AsyncSessionLocal() as s:
            out = await fn(s)
        await engine.dispose()
        return out

    return asyncio.run(main())


def test_disabled_until_password_is_set(client, monkeypatch) -> None:
    s = client.get(f"{API}/status").json()
    assert s["enabled"] is False and "ADMIN_PASSWORD" in s["reason"]
    assert client.post(f"{API}/login", json={"password": "x"}).status_code == 403
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "1234")
    assert client.get(f"{API}/status").json()["enabled"] is True  # 내 PC 에서는 짧아도 된다
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    assert "8자" in client.get(f"{API}/status").json()["reason"]
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", PW)
    monkeypatch.setattr(settings, "JWT_SECRET", "change-me-jwt")
    assert "JWT_SECRET" in client.get(f"{API}/status").json()["reason"]


def test_login_cookie_and_password_change(admin, monkeypatch) -> None:
    res = admin.post(f"{API}/login", json={"password": PW})
    cookie = res.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    assert "Path=/api/v1/admin" in cookie
    assert admin.get(f"{API}/ai").status_code == 200
    # 암호를 바꾸면 이미 받은 토큰도 쓸 수 없다
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "another-pass-456")
    assert admin.get(f"{API}/ai").status_code == 401
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", PW)
    admin.post(f"{API}/logout")
    assert admin.get(f"{API}/ai").status_code == 401


def test_every_settings_api_needs_admin(client, monkeypatch) -> None:
    """일반 사용자 로그인(첫 가입자 포함)으로는 들어갈 수 없다."""
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", PW)
    h = user_login(client)
    for method, path, body in [
        ("GET", "/ai", None), ("GET", "/ai/local/models", None),
        ("PUT", "/ai/local", {"model": None}), ("POST", "/ai/local/test", {"model": "x"}),
        ("PUT", "/ai/keys/groq", {"key": KEY}), ("DELETE", "/ai/keys/groq", None),
        ("POST", "/ai/keys/groq/test", None), ("PUT", "/ai/order", {"order": ["ollama"]}),
        ("PUT", "/ai/budget", {"daily_paid_usd": 1}), ("PUT", "/ai/only", {"model": None}),
    ]:  # fmt: skip
        assert client.request(method, API + path, json=body, headers=h).status_code == 401, path
    # 일반 사용자 토큰을 관리자 쿠키 자리에 넣어도 거부
    client.cookies.set("admin_token", h["Authorization"].split()[1], path=API)
    assert client.get(f"{API}/ai").status_code == 401


def test_login_locks_after_five_failures(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", PW)
    for _ in range(admin_auth.MAX_FAILS):
        assert client.post(f"{API}/login", json={"password": "wrong"}).status_code == 401
    assert client.post(f"{API}/login", json={"password": PW}).status_code == 429  # 맞아도 막힘


def test_cloud_key_is_encrypted_and_used(admin) -> None:
    res = admin.put(f"{API}/ai/keys/groq", json={"key": f"  {KEY}\n"})
    assert res.status_code == 200 and KEY not in res.text
    groq = next(p for p in res.json()["providers"] if p["id"] == "groq")
    assert groq["key_source"] == "admin" and groq["key_tail"] == "WXYZ"

    async def check(s):
        raw = (await s.execute(text("SELECT value::text FROM app_settings"))).scalar_one()
        logs = (await s.execute(text("SELECT coalesce(detail::text,'') FROM audit_log"))).scalars()
        return raw, "".join(logs), await ai_settings.effective_config(s)

    raw, logs, cfg = _run(check)
    assert KEY not in raw and KEY not in logs and "WXYZ" not in logs
    assert factory.provider_key(cfg, "groq") == KEY
    assert factory.build_chain(cfg).members[0].provider == "groq"
    assert KEY not in repr(cfg) and KEY not in cfg.model_dump_json()

    res = admin.delete(f"{API}/ai/keys/groq")
    assert next(p for p in res.json()["providers"] if p["id"] == "groq")["key_source"] is None


def test_bad_key_rejected_without_echo(admin) -> None:
    res = admin.put(f"{API}/ai/keys/groq", json={"key": "sk secret\r\nX-Evil: 1"})
    assert res.status_code == 400 and "secret" not in res.text
    assert admin.put(f"{API}/ai/keys/nope", json={"key": KEY}).status_code == 400


def test_key_unreadable_after_secret_change(admin, monkeypatch) -> None:
    admin.put(f"{API}/ai/keys/groq", json={"key": KEY})
    monkeypatch.setattr(settings, "JWT_SECRET", "another-secret-0123456789abcdef0123456")
    admin.post(f"{API}/login", json={"password": PW})
    groq = next(p for p in admin.get(f"{API}/ai").json()["providers"] if p["id"] == "groq")
    assert groq["unreadable"] and groq["key_source"] is None


def test_paid_key_is_appended_and_budget_gates_it(admin) -> None:
    before = admin.get(f"{API}/ai").json()["order"]
    assert not any(r.startswith("anthropic:") for r in before)
    s = admin.put(f"{API}/ai/keys/anthropic", json={"key": KEY}).json()
    assert s["order"] == [*before, "anthropic:claude-haiku-5-5"]  # 맨 뒤에만 붙는다
    s = admin.put(f"{API}/ai/budget", json={"daily_paid_usd": 0}).json()
    claude = next(c for c in s["choices"] if c["id"] == "anthropic:claude-haiku-5-5")
    assert claude["paid"] and "한도" in claude["problem"]
    assert _run(ai_settings.effective_config).budget.daily_paid_usd == 0
    assert admin.put(f"{API}/ai/budget", json={"daily_paid_usd": -1}).status_code == 422


@respx.mock
def test_local_model_choice_and_order(admin, monkeypatch) -> None:
    respx.get("http://ollama.test/api/tags").mock(httpx.Response(200, json=TAGS))
    names = [m["name"] for m in admin.get(f"{API}/ai/local/models").json()]
    assert names == ["qwen3.5:4b", "qwen3:4b-instruct"]  # 임베딩 모델은 빠진다
    assert admin.put(f"{API}/ai/local", json={"model": "없는모델"}).status_code == 400

    s = admin.put(f"{API}/ai/local", json={"model": "qwen3.5:4b"}).json()
    assert s["local_model"] == "qwen3.5:4b" and s["local_source"] == "admin"
    assert admin.put(f"{API}/ai/order", json={"order": ["ollama", "zai:glm-4.5-flash"]}).is_success
    cfg = _run(ai_settings.effective_config)
    assert cfg.classifier.single.model == "ollama:qwen3.5:4b"
    assert cfg.classifier.fallback_chain == ["zai:glm-4.5-flash"]

    for bad in ([], ["ollama", "ollama"], ["groq:unknown"]):
        assert admin.put(f"{API}/ai/order", json={"order": bad}).status_code == 400
    monkeypatch.setattr(settings, "LOCAL_AI_MODEL", "qwen3:8b")
    s = admin.put(f"{API}/ai/local", json={"model": None}).json()  # .env 값으로 되돌리기
    assert s["local_source"] == "env"


@respx.mock
def test_key_and_local_checks(admin) -> None:
    admin.put(f"{API}/ai/keys/openrouter", json={"key": KEY})
    route = respx.get("https://openrouter.ai/api/v1/key").mock(httpx.Response(401))
    res = admin.post(f"{API}/ai/keys/openrouter/test").json()
    assert res["ok"] is False and KEY not in res["message"]
    route.mock(httpx.Response(200, json={}))
    assert admin.post(f"{API}/ai/keys/openrouter/test").json()["ok"] is True

    respx.get("http://ollama.test/api/tags").mock(httpx.Response(200, json=TAGS))
    chat = respx.post("http://ollama.test/api/chat")
    chat.mock(httpx.Response(200, json={"message": {"content": "형식이 아닌 답"}}))
    res = admin.post(f"{API}/ai/local/test", json={"model": "qwen3.5:4b"}).json()
    assert res["ok"] is False and "형식" in res["message"]


def test_env_local_model_replaces_yaml() -> None:
    cfg = with_local_model(load_config(), "qwen3.5:9b")
    assert cfg.classifier.fallback_chain[-1] == "ollama:qwen3.5:9b"
    assert load_config().classifier.fallback_chain[-1] == "ollama:qwen3:4b-instruct"


async def test_openai_uses_new_token_parameter() -> None:
    """OpenAI 추론 모델은 max_tokens·temperature 를 받지 않는다."""
    import httpx2
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient

    from classifiers.base import Context

    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx2.Response(500, json={})

    def make(provider):
        http = DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
        return OpenAICompatClassifier(
            provider, "m", "http://x.test", "k", prompt_version="v3",
            client=AsyncOpenAI(api_key="k", base_url="http://x.test", max_retries=0,
                               http_client=http),
            extra_body={"reasoning_effort": "none"} if provider == "openai" else None,
        )  # fmt: skip

    for p in ("openai", "groq"):
        with pytest.raises(Exception, match="일시 장애"):
            await make(p).classify_batch(["안녕"], Context("test", ""))
    assert "max_tokens" not in sent[0] and "temperature" not in sent[0]
    assert sent[0]["max_completion_tokens"] and sent[0]["reasoning_effort"] == "none"
    assert sent[1]["max_tokens"] and sent[1]["temperature"] == 0


def test_only_one_model(admin) -> None:
    """하나만 고르면 예비·합의·재검증을 모두 끈다. 순서는 그대로 남아 있어 되돌릴 수 있다."""
    assert admin.put(f"{API}/ai/only", json={"model": "groq:unknown"}).status_code == 400
    res = admin.put(f"{API}/ai/only", json={"model": "anthropic:claude-haiku-5-5"})
    assert res.status_code == 400 and "키 없음" in res.json()["message"]

    before = admin.get(f"{API}/ai").json()["order"]
    s = admin.put(f"{API}/ai/only", json={"model": "ollama"}).json()
    assert s["only"] == "ollama" and s["order"] == before
    c = _run(ai_settings.effective_config).classifier
    assert c.single.model.startswith("ollama:")
    assert c.fallback_chain == [] and c.parallel.models == [] and c.legal_reverify is None

    assert admin.put(f"{API}/ai/only", json={"model": None}).json()["only"] is None
    assert _run(ai_settings.effective_config).classifier.fallback_chain


def test_local_mode_admin_uses_redis_and_applies_to_analysis(monkeypatch) -> None:
    """local 모드는 PostgreSQL 없이 열리고, 고른 AI 가 다음 분석에 쓰인다."""
    import fakeredis
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import admin as ep
    from app.core.config import Settings
    from app.main import create_app
    from app.services.analyze import _config
    from app.services.budget_redis import RedisBudget

    server = fakeredis.FakeServer()

    class FakeRedis:
        from_url = staticmethod(lambda url: fakeredis.FakeAsyncRedis(server=server))

    monkeypatch.setattr(ep, "Redis", FakeRedis)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "1234")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://ollama.test")
    with TestClient(create_app(Settings(STORAGE_MODE="local")), client=("127.0.0.1", 50000)) as c:
        assert c.get(f"{API}/ai").status_code == 401
        for _ in range(admin_auth.MAX_FAILS - 1):
            assert c.post(f"{API}/login", json={"password": "0000"}).status_code == 401
        assert c.post(f"{API}/login", json={"password": "1234"}).status_code == 204
        assert c.put(f"{API}/ai/only", json={"model": "ollama"}).json()["only"] == "ollama"
        raw = c.put(f"{API}/ai/keys/groq", json={"key": KEY})
        assert raw.status_code == 200 and KEY not in raw.text
        c.cookies.clear()
        for _ in range(admin_auth.MAX_FAILS):
            assert c.post(f"{API}/login", json={"password": "0000"}).status_code == 401
        assert c.post(f"{API}/login", json={"password": "1234"}).status_code == 429

    async def check():
        redis = fakeredis.FakeAsyncRedis(server=server)
        assert KEY.encode() not in await redis.get("admin:ai")
        return await _config(RedisBudget(redis))

    cfg = asyncio.run(check())
    assert cfg.classifier.single.model.startswith("ollama:") and not cfg.classifier.fallback_chain


@pytest.mark.parametrize(
    ("allowed", "ip", "ok"),
    [
        ("127.0.0.1,::1", "loopback", True),
        ("::1", "loopback", True),
        ("127.0.0.1,::1", "192.168.0.9", False),
        ("203.0.113.7", "203.0.113.7", True),
        ("203.0.113.7", "203.0.113.8", False),
        ("203.0.113.7", "loopback", False),
        ("192.168.0.0/24", "192.168.0.9", True),
        ("192.168.0.0/24, 잘못된값", "10.0.0.1", False),
        ("", "loopback", False),
        ("0.0.0.0/0", "testclient", False),
    ],
)
def test_allowed_ips(monkeypatch, allowed, ip, ok) -> None:
    monkeypatch.setattr(settings, "ADMIN_ALLOWED_IPS", allowed)
    if ok:
        admin_auth.ensure_ip_allowed(ip)
    else:
        with pytest.raises(admin_auth.AdminIpError):
            admin_auth.ensure_ip_allowed(ip)


def test_other_ip_cannot_open_any_admin_path(admin, monkeypatch) -> None:
    """로그인한 쿠키가 있어도 허용하지 않은 IP 면 상태 조회와 로그인까지 모두 막는다."""
    monkeypatch.setattr(settings, "ADMIN_ALLOWED_IPS", "203.0.113.7")
    for res in (
        admin.get(f"{API}/status"),
        admin.post(f"{API}/login", json={"password": PW}),
        admin.get(f"{API}/ai"),
        admin.put(f"{API}/ai/only", json={"model": None}),
    ):
        assert res.status_code == 403 and res.json()["code"] == "ADMIN_IP_BLOCKED"


async def test_forged_forwarded_header_is_not_trusted() -> None:
    """프론트 서버(Vite)는 실제 IP 를 뒤에 붙인다. 앞에 127.0.0.1 을 꾸며 넣어도 실제 IP 로 본다."""
    from fastapi import Request
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from app.api.deps import client_ip

    seen = []

    async def app(scope, receive, send):
        seen.append(client_ip(Request(scope)))

    for value in (b"127.0.0.1,192.168.0.9", b"127.0.0.1, ::ffff:192.168.0.9", b"::1"):
        scope = {
            "type": "http",
            "client": ("127.0.0.1", 1),
            "headers": [(b"x-forwarded-for", value)],
        }
        await ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")(scope, None, None)
    assert seen == ["192.168.0.9", "192.168.0.9", "loopback"]
