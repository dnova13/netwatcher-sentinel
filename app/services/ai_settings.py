"""관리자 페이지에서 바꾸는 AI 설정: 로컬 모델, 공급자 키, 순서, 하루 비용 한도.

설정 파일(classifier.yaml)과 .env 가 기본값이고, 여기 저장한 값이 우선한다.
작업마다 effective_config() 로 새로 읽으므로 서버를 다시 켜지 않아도 다음 작업부터 적용된다.
"""

import asyncio
import re
import time
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.secretbox import seal, unseal
from app.schemas.admin import AiSettingsRead, LocalModel, ModelChoice, ProviderRead, TestResult
from app.services.admin_store import AdminStore, DbStore
from classifiers import factory
from classifiers.base import ClassifierError, Context
from classifiers.chain import PAID_PROVIDERS
from classifiers.config import (
    ClassifierConfig,
    get_config,
    is_local,
    split_model_ref,
    with_local_model,
)

LOCAL = "ollama"  # 순서에서 로컬 AI 를 가리키는 이름. 모델을 바꿔도 순서는 그대로다
PROVIDERS = {
    "groq": "Groq",
    "zai": "Z.ai",
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Claude (Anthropic)",
}
TEST_TIMEOUT = 180  # 큰 로컬 모델은 올리는 데만 1분이 넘는다
_KEY = re.compile(r"[\x21-\x7e]{8,500}")


class AiSettingsError(AppError):
    status_code = 400
    code = "AI_SETTINGS"


def _base(saved: dict[str, Any]) -> ClassifierConfig:
    """설정 파일에 로컬 모델만 반영한 사본."""
    cfg = get_config().model_copy(deep=True)
    return with_local_model(cfg, saved.get("local_model") or "")


def _default_order(cfg: ClassifierConfig) -> list[str]:
    return list(dict.fromkeys([cfg.classifier.single.model, *cfg.classifier.fallback_chain]))


def _choices(cfg: ClassifierConfig) -> dict[str, str]:
    """고를 수 있는 모델: 저장하는 이름 → 실제 '공급자:모델'."""
    refs = dict.fromkeys([*_default_order(cfg), *cfg.optional_models])
    out = {LOCAL if is_local(r) else r: r for r in refs}
    out.setdefault(LOCAL, f"ollama:{settings.LOCAL_AI_MODEL.strip() or 'qwen3:4b-instruct'}")
    return out


def _saved_keys(saved: dict[str, Any]) -> dict[str, str]:
    return {p: k for p, t in saved.get("keys", {}).items() if (k := unseal(t))}


def _order(cfg: ClassifierConfig, saved: dict[str, Any]) -> list[str]:
    """저장한 순서. 설정 파일에서 사라진 모델은 빼고, 남는 것이 없으면 기본 순서."""
    choices = _choices(cfg)
    kept = [r for r in saved.get("order", []) if r in choices]
    return kept or [LOCAL if is_local(r) else r for r in _default_order(cfg)]


def _only(choices: dict[str, str], saved: dict[str, Any]) -> str | None:
    only = saved.get("only")
    return only if only in choices else None


def apply(saved: dict[str, Any]) -> ClassifierConfig:
    cfg = _base(saved)
    choices = _choices(cfg)
    if saved.get("local_model"):
        choices[LOCAL] = f"ollama:{saved['local_model']}"
    refs = [choices[r] for r in _order(cfg, saved)]
    if only := _only(choices, saved):
        # 하나만 쓰기: 예비, 합의, 재검증까지 모두 끄고 이 AI 의 판정만 본다
        refs = [choices[only]]
        cfg.classifier.parallel.models, cfg.classifier.legal_reverify = [], None
    cfg.classifier.single.model, cfg.classifier.fallback_chain = refs[0], refs[1:]
    cfg.api_keys = _saved_keys(saved)
    if "daily_paid_usd" in saved:
        cfg.budget.daily_paid_usd = saved["daily_paid_usd"]
    return cfg


async def effective_config(session: AsyncSession) -> ClassifierConfig:
    """분류·평가·사이트 분석 작업이 쓰는 최종 설정."""
    return apply(await DbStore(session).load())


def _tail(key: str) -> str:
    return key[-4:] if len(key) >= 12 else ""


def _problem(cfg: ClassifierConfig, ref: str) -> str | None:
    """지금 부를 수 없는 이유."""
    provider, _ = split_model_ref(ref)
    if provider == "ollama":
        return None if settings.OLLAMA_BASE_URL else ".env 에 OLLAMA_BASE_URL 이 없음"
    if not factory.provider_key(cfg, provider):
        return "키 없음"
    if provider in PAID_PROVIDERS:
        if cfg.budget.daily_paid_usd <= 0:
            return "하루 비용 한도가 0"
        if ref not in cfg.budget.pricing:
            return "설정 파일에 가격이 없음"
    return None


async def read(store: AdminStore) -> AiSettingsRead:
    saved = await store.load()
    cfg, base = apply(saved), _base(saved)
    local = saved.get("local_model") or settings.LOCAL_AI_MODEL.strip()
    choices = _choices(base)
    if local:
        choices[LOCAL] = f"ollama:{local}"
    keys, providers = _saved_keys(saved), []
    for pid, name in PROVIDERS.items():
        key = factory.provider_key(cfg, pid)
        source = "admin" if pid in keys else ("env" if key else None)
        providers.append(
            ProviderRead(
                id=pid, name=name, paid=pid in PAID_PROVIDERS,
                key_source=source, key_tail=_tail(key),
                # 저장은 했지만 JWT_SECRET 이 바뀌어 풀 수 없는 키
                unreadable=pid in saved.get("keys", {}) and pid not in keys,
            )
        )  # fmt: skip
    return AiSettingsRead(
        local_model=split_model_ref(choices[LOCAL])[1],
        local_source="admin" if saved.get("local_model") else "env",
        local_configured=bool(settings.OLLAMA_BASE_URL),
        providers=providers,
        order=_order(base, saved),
        only=_only(choices, saved),
        choices=[
            ModelChoice(
                id=k, provider=split_model_ref(r)[0], model=split_model_ref(r)[1],
                paid=split_model_ref(r)[0] in PAID_PROVIDERS, problem=_problem(cfg, r),
            )
            for k, r in choices.items()
        ],
        daily_paid_usd=cfg.budget.daily_paid_usd,
    )  # fmt: skip


# ---- 로컬 AI ----


def _ollama() -> httpx.AsyncClient:
    if not settings.OLLAMA_BASE_URL:
        raise AiSettingsError(".env 의 OLLAMA_BASE_URL 에 Ollama 서버 주소를 넣으세요.")
    key = settings.OLLAMA_API_KEY
    return httpx.AsyncClient(
        base_url=settings.OLLAMA_BASE_URL, timeout=15,
        headers={"Authorization": f"Bearer {key}"} if key else None,
    )  # fmt: skip


async def local_models() -> list[LocalModel]:
    """Ollama 서버에 설치된 모델. 글을 쓰지 못하는 임베딩 모델은 뺀다."""
    try:
        async with _ollama() as c:
            res = await c.get("/api/tags")
            res.raise_for_status()
            rows = res.json()["models"]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        raise AiSettingsError(f"Ollama 서버에 연결할 수 없습니다 ({type(e).__name__}).") from e
    return [
        LocalModel(name=m["name"], size_gb=round(m.get("size", 0) / 1e9, 1))
        for m in rows
        if not any("bert" in f for f in (m.get("details") or {}).get("families") or [])
    ]


async def set_local_model(store: AdminStore, model: str | None) -> None:
    """None 이면 .env 의 값으로 되돌린다."""
    if model is not None and model not in {m.name for m in await local_models()}:
        raise AiSettingsError("Ollama 서버에 설치되지 않은 모델입니다.")

    def change(v: dict[str, Any]) -> None:
        if model is None:
            v.pop("local_model", None)
        else:
            v["local_model"] = model

    await store.edit("admin.local_model", {"model": model}, change)


async def test_local(model: str) -> TestResult:
    """지어낸 문장 1개를 실제로 분류해 본다."""
    if model not in {m.name for m in await local_models()}:
        raise AiSettingsError("Ollama 서버에 설치되지 않은 모델입니다.")
    started = time.perf_counter()
    try:
        res = await asyncio.wait_for(
            factory.build(f"ollama:{model}").classify_batch(
                ["설명이 정말 친절해서 큰 도움이 됐어요"], Context("test", "연결 확인")
            ),
            TEST_TIMEOUT,
        )
    except TimeoutError:
        return TestResult(ok=False, message=f"{TEST_TIMEOUT}초 안에 답하지 못했습니다.")
    except ClassifierError as e:
        return TestResult(ok=False, message=str(e))
    took = time.perf_counter() - started
    if 0 not in res.results:
        return TestResult(
            ok=False, message="답은 왔지만 정해진 형식이 아닙니다. 분류에 쓸 수 없습니다."
        )
    return TestResult(ok=True, message=f"정상입니다. {took:.1f}초 걸렸습니다.")


# ---- 클라우드 AI ----


def _known(provider: str) -> None:
    if provider not in PROVIDERS:
        raise AiSettingsError("지원하지 않는 AI 입니다.")


async def set_key(store: AdminStore, provider: str, key: str) -> None:
    _known(provider)
    key = key.strip()
    if not _KEY.fullmatch(key):
        raise AiSettingsError("키 형식이 맞지 않습니다. 공백 없이 전체를 붙여 넣으세요.")
    sealed = seal(key)

    def change(v: dict[str, Any]) -> None:
        v["keys"] = {**v.get("keys", {}), provider: sealed}
        # 유료 AI 는 기본 순서에 없으므로, 키를 넣으면 맨 뒤에 붙여 켠다
        if provider in PAID_PROVIDERS:
            cfg = _base(v)
            order = _order(cfg, v)
            mine = [r for r in _choices(cfg) if r.startswith(f"{provider}:")]
            if not set(mine) & set(order):
                v["order"] = [*order, *mine]

    await store.edit("admin.key_set", {"provider": provider}, change)


async def delete_key(store: AdminStore, provider: str) -> None:
    """관리자 페이지에서 넣은 키만 지운다. .env 에 키가 있으면 그것을 다시 쓴다."""
    _known(provider)

    def change(v: dict[str, Any]) -> None:
        v["keys"] = {p: k for p, k in v.get("keys", {}).items() if p != provider}

    await store.edit("admin.key_delete", {"provider": provider}, change)


async def test_key(store: AdminStore, provider: str) -> TestResult:
    """글을 보내지 않고 키만 확인한다 (한도와 비용을 쓰지 않는다)."""
    _known(provider)
    cfg = apply(await store.load())
    key = factory.provider_key(cfg, provider)
    if not key:
        return TestResult(ok=False, message="키가 없습니다.")
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/models"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        # OpenRouter 의 모델 목록은 키가 없어도 열리므로 키 정보를 묻는다
        path = "/key" if provider == "openrouter" else "/models"
        url = f"{cfg.providers[provider].base_url}{path}"
        headers = {"Authorization": f"Bearer {key}"}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            res = await c.get(url, headers=headers)
    except httpx.HTTPError as e:
        return TestResult(ok=False, message=f"서버에 연결하지 못했습니다 ({type(e).__name__}).")
    if res.status_code == 200:
        return TestResult(ok=True, message="키가 정상입니다.")
    if res.status_code in (401, 403):
        return TestResult(ok=False, message="키가 맞지 않거나 권한이 없습니다.")
    return TestResult(ok=False, message=f"확인하지 못했습니다 (HTTP {res.status_code}).")


async def set_order(store: AdminStore, order: list[str]) -> None:
    if not order or len(set(order)) != len(order):
        raise AiSettingsError("AI 를 하나 이상, 겹치지 않게 고르세요.")
    if set(order) - set(_choices(_base(await store.load()))):
        raise AiSettingsError("고를 수 없는 AI 가 들어 있습니다.")
    await store.edit("admin.order", {"order": order}, lambda v: v.update(order=order))


async def set_budget(store: AdminStore, usd: float) -> None:
    await store.edit(
        "admin.budget", {"daily_paid_usd": usd}, lambda v: v.update(daily_paid_usd=usd)
    )


async def set_only(store: AdminStore, model: str | None) -> None:
    """이 AI 만 쓴다 (성능 시험용). None 이면 순위대로 쓴다."""
    if model is not None:
        choice = next((c for c in (await read(store)).choices if c.id == model), None)
        if choice is None:
            raise AiSettingsError("고를 수 없는 AI 입니다.")
        if choice.problem:
            raise AiSettingsError(f"지금은 쓸 수 없는 AI 입니다 ({choice.problem}).")

    def change(v: dict[str, Any]) -> None:
        if model is None:
            v.pop("only", None)
        else:
            v["only"] = model

    await store.edit("admin.only", {"model": model}, change)
