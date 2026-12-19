"""config/classifier.yaml 로더."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from app.core.config import settings


class SingleConfig(BaseModel):
    model: str


class ClassifierSection(BaseModel):
    mode: Literal["single", "parallel"] = "single"
    batch_size: int = Field(25, ge=1, le=100)
    single: SingleConfig
    response_format: Literal["json_object", "json_schema"] = "json_object"
    max_output_tokens: int = 6000
    timeout_seconds: float = 60
    # single 모델이 한도·장애로 실패하면 순서대로 넘어간다 (설계서 7.5)
    fallback_chain: list[str] = Field(default_factory=list)
    # 법적 플래그가 붙은 건을 다시 판정할 모델 (유료 권장). 비우거나 키가 없으면 하지 않는다
    legal_reverify: str | None = None


class ProviderConfig(BaseModel):
    base_url: str | None = None  # anthropic 은 SDK 기본 주소를 쓴다
    api_key_env: str | None = None  # ollama 는 키가 없다
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None  # anthropic 전용


class BudgetSection(BaseModel):
    daily_calls: dict[str, int] = Field(default_factory=dict)
    # 유료 공급자 하루 비용 상한(달러). 0 이면 유료 호출을 하지 않는다
    daily_paid_usd: float = 0
    # '공급자:모델' → [입력, 출력] 100만 토큰당 달러. 유료 모델은 여기 없으면 호출하지 않는다
    pricing: dict[str, tuple[float, float]] = Field(default_factory=dict)


class ClassifierConfig(BaseModel):
    prompt_version: str = "v2"
    classifier: ClassifierSection
    providers: dict[str, ProviderConfig]
    budget: BudgetSection = Field(default_factory=BudgetSection)


def load_config(path: Path | None = None) -> ClassifierConfig:
    raw = yaml.safe_load((path or settings.CLASSIFIER_CONFIG).read_text(encoding="utf-8"))
    return ClassifierConfig.model_validate(raw)


@lru_cache
def get_config() -> ClassifierConfig:
    return load_config()


def split_model_ref(ref: str) -> tuple[str, str]:
    """'groq:openai/gpt-oss-120b' → ('groq', 'openai/gpt-oss-120b').

    OpenRouter 모델 ID 에도 ':'(예: ':free')가 들어가므로 첫 번째 ':' 에서만 자른다.
    """
    provider, sep, model = ref.partition(":")
    if not sep or not model:
        raise ValueError(f"모델 표기는 '공급자:모델' 형식이어야 합니다: {ref}")
    return provider, model
