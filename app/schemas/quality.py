"""모델 품질과 정답 세트 평가 스키마."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ModelRow(BaseModel):
    provider: str
    model: str
    calls: int
    items: int
    ok: int
    blocked: int
    error: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float | None
    human_n: int
    human_same: int
    vote_n: int
    vote_same: int


class BudgetRow(BaseModel):
    key: str
    used: float
    limit: float
    unit: str


class QualityRead(BaseModel):
    days: int
    models: list[ModelRow]
    agreement: dict[str, int]
    budgets: list[BudgetRow]


class GoldModel(BaseModel):
    ref: str
    paid: bool


class GoldStatus(BaseModel):
    total: int
    labeled: int
    models: list[GoldModel]


class GoldNext(BaseModel):
    id: int
    platform: str
    context: str
    body: str


class GoldSample(BaseModel):
    count: int = Field(200, ge=1, le=500)


class EvalCreate(BaseModel):
    model: str = Field(max_length=200)


class EvalRead(BaseModel):
    id: int
    model: str
    prompt_version: str
    status: str
    total: int
    metrics: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None

    model_config = {"from_attributes": True}
