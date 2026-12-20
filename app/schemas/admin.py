from typing import Literal

from pydantic import BaseModel, Field


class AdminStatus(BaseModel):
    enabled: bool
    reason: str | None  # 열 수 없는 이유
    logged_in: bool


class AdminLogin(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class ProviderRead(BaseModel):
    id: str
    name: str
    paid: bool
    key_source: Literal["admin", "env"] | None
    key_tail: str  # 끝 4자리만
    unreadable: bool


class ModelChoice(BaseModel):
    id: str
    provider: str
    model: str
    paid: bool
    problem: str | None  # 지금 부를 수 없는 이유


class AiSettingsRead(BaseModel):
    local_model: str
    local_source: Literal["admin", "env"]
    local_configured: bool
    providers: list[ProviderRead]
    order: list[str]
    only: str | None  # 이 AI 만 쓰는 중. None 이면 순위대로
    choices: list[ModelChoice]
    daily_paid_usd: float


class LocalModel(BaseModel):
    name: str
    size_gb: float


class LocalModelUpdate(BaseModel):
    model: str | None = Field(max_length=200)


class LocalTest(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class KeyUpdate(BaseModel):
    key: str


class OrderUpdate(BaseModel):
    order: list[str] = Field(max_length=20)


class OnlyUpdate(BaseModel):
    model: str | None = Field(max_length=200)


class BudgetUpdate(BaseModel):
    daily_paid_usd: float = Field(ge=0, le=100)


class TestResult(BaseModel):
    __test__ = False  # pytest 가 테스트 클래스로 오해하지 않게

    ok: bool
    message: str
