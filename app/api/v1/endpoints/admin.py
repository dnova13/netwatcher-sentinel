"""관리자 페이지 (두 모드 공통). 로그인은 .env 의 ADMIN_PASSWORD, 이후는 httpOnly 쿠키."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from redis.asyncio import Redis

from app.api.deps import ClientIp, SessionDep
from app.core.config import settings
from app.schemas.admin import (
    AdminLogin,
    AdminStatus,
    AiSettingsRead,
    BudgetUpdate,
    KeyUpdate,
    LocalModel,
    LocalModelUpdate,
    LocalTest,
    OnlyUpdate,
    OrderUpdate,
    TestResult,
)
from app.services import admin_auth, ai_settings
from app.services.admin_store import AdminStore, DbStore, RedisStore

COOKIE = "admin_token"
PATH = f"{settings.API_V1_PREFIX}/admin"


async def require_allowed_ip(ip: ClientIp) -> None:
    admin_auth.ensure_ip_allowed(ip)


async def require_admin(admin_token: str | None = Cookie(None)) -> None:
    admin_auth.ensure_enabled()
    if not admin_auth.token_is_valid(admin_token):
        raise admin_auth.AdminAuthError("관리자 로그인이 필요합니다.")


async def get_store(request: Request, session: SessionDep) -> AsyncIterator[AdminStore]:
    """local 모드는 PostgreSQL 에 접속하지 않는다 (세션은 쿼리를 보내기 전에는 연결하지 않는다)."""
    if request.app.state.settings.is_db_mode:
        yield DbStore(session)
        return
    redis = Redis.from_url(settings.REDIS_URL)
    try:
        yield RedisStore(redis)
    finally:
        await redis.aclose()


StoreDep = Annotated[AdminStore, Depends(get_store)]


router = APIRouter(dependencies=[Depends(require_allowed_ip)])
ai = APIRouter(prefix="/ai", dependencies=[Depends(require_admin)])


@router.get("/status", response_model=AdminStatus)
async def admin_status(admin_token: str | None = Cookie(None)) -> AdminStatus:
    reason = admin_auth.disabled_reason()
    return AdminStatus(
        enabled=reason is None, reason=reason, logged_in=admin_auth.token_is_valid(admin_token)
    )


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def admin_login(body: AdminLogin, ip: ClientIp, response: Response, store: StoreDep) -> None:
    token = await admin_auth.login(store, body.password, ip)
    response.set_cookie(
        COOKIE, token, max_age=settings.ADMIN_SESSION_MINUTES * 60, httponly=True,
        secure=settings.COOKIE_SECURE, samesite="strict", path=PATH,
    )  # fmt: skip


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def admin_logout(response: Response) -> None:
    response.delete_cookie(COOKIE, path=PATH)


@ai.get("", response_model=AiSettingsRead)
async def read_settings(store: StoreDep) -> AiSettingsRead:
    return await ai_settings.read(store)


@ai.get("/local/models", response_model=list[LocalModel])
async def installed_models() -> list[LocalModel]:
    return await ai_settings.local_models()


@ai.put("/local", response_model=AiSettingsRead)
async def choose_local(body: LocalModelUpdate, store: StoreDep) -> AiSettingsRead:
    await ai_settings.set_local_model(store, body.model)
    return await ai_settings.read(store)


@ai.post("/local/test", response_model=TestResult)
async def test_local(body: LocalTest) -> TestResult:
    return await ai_settings.test_local(body.model)


@ai.put("/keys/{provider}", response_model=AiSettingsRead)
async def save_key(provider: str, body: KeyUpdate, store: StoreDep) -> AiSettingsRead:
    await ai_settings.set_key(store, provider, body.key)
    return await ai_settings.read(store)


@ai.delete("/keys/{provider}", response_model=AiSettingsRead)
async def remove_key(provider: str, store: StoreDep) -> AiSettingsRead:
    await ai_settings.delete_key(store, provider)
    return await ai_settings.read(store)


@ai.post("/keys/{provider}/test", response_model=TestResult)
async def test_key(provider: str, store: StoreDep) -> TestResult:
    return await ai_settings.test_key(store, provider)


@ai.put("/order", response_model=AiSettingsRead)
async def save_order(body: OrderUpdate, store: StoreDep) -> AiSettingsRead:
    await ai_settings.set_order(store, body.order)
    return await ai_settings.read(store)


@ai.put("/only", response_model=AiSettingsRead)
async def save_only(body: OnlyUpdate, store: StoreDep) -> AiSettingsRead:
    await ai_settings.set_only(store, body.model)
    return await ai_settings.read(store)


@ai.put("/budget", response_model=AiSettingsRead)
async def save_budget(body: BudgetUpdate, store: StoreDep) -> AiSettingsRead:
    await ai_settings.set_budget(store, body.daily_paid_usd)
    return await ai_settings.read(store)


router.include_router(ai)
