"""config/classifier.yaml 로더."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from app.core.config import settings


class SingleConfig(BaseModel):
    model: str


class ParallelConfig(BaseModel):
    models: list[str] = Field(default_factory=list)


class PromoteConfig(BaseModel):
    confidence_below: float = Field(0.6, ge=0, le=1)
    on_legal_flag: bool = True


class ClassifierSection(BaseModel):
    mode: Literal["single", "parallel"] = "single"
    batch_size: int = Field(25, ge=1, le=100)
    single: SingleConfig
    response_format: Literal["json_object", "json_schema"] = "json_object"
    max_output_tokens: int = 6000
    timeout_seconds: float = 60
    # 애매한 건만 다른 모델로 다시 판정해 합의를 낸다 (설계서 8장). 비우면 하지 않는다
    parallel: ParallelConfig = Field(default_factory=ParallelConfig)
    promote: PromoteConfig = Field(default_factory=PromoteConfig)
    overrides: dict[str, Literal["single", "parallel"]] = Field(default_factory=dict)
    # single 모델이 한도·장애로 실패하면 순서대로 넘어간다 (설계서 7.5)
    fallback_chain: list[str] = Field(default_factory=list)
    # 법적 플래그가 붙은 건을 다시 판정할 모델 (유료 권장). 비우거나 키가 없으면 하지 않는다
    legal_reverify: str | None = None


class ProviderConfig(BaseModel):
    base_url: str | None = None  # anthropic 은 SDK 기본 주소를 쓴다
    api_key_env: str | None = None  # ollama 는 키가 없다
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None  # anthropic 전용
    # 느린 공급자만 따로 길게 준다 (없으면 classifier.timeout_seconds)
    timeout_seconds: float | None = None
    # 요청에 그대로 덧붙이는 공급자 전용 옵션 (OpenAI 호환 공급자만)
    extra_body: dict[str, Any] | None = None


class BudgetSection(BaseModel):
    daily_calls: dict[str, int] = Field(default_factory=dict)
    # 유료 공급자 하루 비용 상한(달러). 0 이면 유료 호출을 하지 않는다
    daily_paid_usd: float = 0
    # '공급자:모델' → [입력, 출력] 100만 토큰당 달러. 유료 모델은 여기 없으면 호출하지 않는다
    pricing: dict[str, tuple[float, float]] = Field(default_factory=dict)


class SiteLearningSection(BaseModel):
    # 댓글 위치를 반복 구조로 못 찾았을 때 물어볼 모델 (글자를 지운 태그 뼈대만 보낸다)
    model: str | None = None


class ClassifierConfig(BaseModel):
    prompt_version: str = "v2"
    classifier: ClassifierSection
    providers: dict[str, ProviderConfig]
    budget: BudgetSection = Field(default_factory=BudgetSection)
    site_learning: SiteLearningSection = Field(default_factory=SiteLearningSection)
    # 관리자 페이지에서 순서에 더할 수 있는 모델. 유료 공급자는 키를 넣으면 맨 뒤에 자동으로 붙는다
    optional_models: list[str] = Field(default_factory=list)
    # 관리자 페이지에서 넣은 키 (공급자 → 키). 설정 파일에는 쓰지 않는다. 로그에 남지 않게 숨긴다
    api_keys: dict[str, str] = Field(default_factory=dict, exclude=True, repr=False)


def load_config(path: Path | None = None) -> ClassifierConfig:
    raw = yaml.safe_load((path or settings.CLASSIFIER_CONFIG).read_text(encoding="utf-8"))
    return ClassifierConfig.model_validate(raw)


def with_local_model(cfg: ClassifierConfig, model: str) -> ClassifierConfig:
    """설정에 적힌 Ollama 모델을 모두 이 모델로 바꾼 사본. 빈 값이면 그대로 돌려준다."""
    if not model:
        return cfg
    cfg = cfg.model_copy(deep=True)

    def swap(refs: list[str]) -> list[str]:
        return list(dict.fromkeys(f"ollama:{model}" if is_local(r) else r for r in refs))

    c = cfg.classifier
    c.single.model = swap([c.single.model])[0]
    c.fallback_chain = swap(c.fallback_chain)
    c.parallel.models = swap(c.parallel.models)
    return cfg


def is_local(ref: str) -> bool:
    return ref.startswith("ollama:")


@lru_cache
def get_config() -> ClassifierConfig:
    """설정 파일 + .env 의 로컬 모델. 관리자 설정까지 합친 값은 services.ai_settings 에서 얻는다."""
    return with_local_model(load_config(), settings.LOCAL_AI_MODEL.strip())


def split_model_ref(ref: str) -> tuple[str, str]:
    """'groq:openai/gpt-oss-120b' → ('groq', 'openai/gpt-oss-120b').

    OpenRouter 모델 ID 에도 ':'(예: ':free')가 들어가므로 첫 번째 ':' 에서만 자른다.
    """
    provider, sep, model = ref.partition(":")
    if not sep or not model:
        raise ValueError(f"모델 표기는 '공급자:모델' 형식이어야 합니다: {ref}")
    return provider, model
