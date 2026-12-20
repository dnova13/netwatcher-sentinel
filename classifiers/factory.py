"""설정의 '공급자:모델' 표기로 분류기를 만든다."""

import os

from app.core.config import settings
from classifiers.base import Classifier, ClassifierError
from classifiers.chain import BudgetGate, CounterStore, FallbackClassifier
from classifiers.claude import ClaudeClassifier
from classifiers.config import ClassifierConfig, get_config, is_local, split_model_ref
from classifiers.ollama import OllamaClassifier
from classifiers.openai_compat import OpenAICompatClassifier

# OpenAI 호환 API 로 처리하는 공급자
OPENAI_COMPAT = {"groq", "openrouter", "zai", "openai"}


def _api_key(env_name: str) -> str:
    return getattr(settings, env_name, "") or os.environ.get(env_name, "")


def provider_key(cfg: ClassifierConfig, provider: str) -> str:
    """관리자 페이지에서 넣은 키가 있으면 그것을, 없으면 .env 의 키를 쓴다."""
    pc = cfg.providers.get(provider)
    env = _api_key(pc.api_key_env) if pc and pc.api_key_env else ""
    return cfg.api_keys.get(provider) or env


def build(ref: str, config: ClassifierConfig | None = None) -> Classifier:
    cfg = config or get_config()
    provider, model = split_model_ref(ref)
    pc = cfg.providers.get(provider)
    if pc is None:
        raise ClassifierError(f"config/classifier.yaml 에 공급자 설정이 없습니다: {provider}")
    if provider == "anthropic":
        return ClaudeClassifier(
            model=model,
            api_key=provider_key(cfg, provider),
            prompt_version=cfg.prompt_version,
            effort=pc.effort or "low",
            max_output_tokens=cfg.classifier.max_output_tokens,
            timeout=max(cfg.classifier.timeout_seconds, 120),
        )
    if provider == "ollama":
        return OllamaClassifier(
            model=model,
            base_url=settings.OLLAMA_BASE_URL or pc.base_url or "http://localhost:11434",
            prompt_version=cfg.prompt_version,
            api_key=settings.OLLAMA_API_KEY,
        )
    if provider not in OPENAI_COMPAT:
        raise ClassifierError(f"지원하지 않는 공급자입니다: {provider}")
    if not pc.base_url or not pc.api_key_env:
        raise ClassifierError(f"{provider} 설정에 base_url·api_key_env 가 필요합니다.")
    return OpenAICompatClassifier(
        provider=provider,
        model=model,
        base_url=pc.base_url,
        api_key=provider_key(cfg, provider),
        prompt_version=cfg.prompt_version,
        response_format=cfg.classifier.response_format,
        max_output_tokens=cfg.classifier.max_output_tokens,
        timeout=pc.timeout_seconds or cfg.classifier.timeout_seconds,
        extra_body=pc.extra_body,
    )


def build_single(config: ClassifierConfig | None = None) -> Classifier:
    cfg = config or get_config()
    return build(cfg.classifier.single.model, cfg)


def build_chain(
    config: ClassifierConfig | None = None, store: CounterStore | None = None
) -> FallbackClassifier:
    """single 모델 + fallback_chain. 키가 없는 모델은 빼고 만든다 (하나도 없으면 오류)."""
    cfg = config or get_config()
    members: list[Classifier] = []
    errors: list[str] = []
    fallbacks = [
        ref
        for ref in cfg.classifier.fallback_chain
        # Ollama 는 키가 없어 늘 만들어진다. 서버 주소를 정한 경우에만 예비로 쓴다
        if not is_local(ref) or settings.OLLAMA_BASE_URL
    ]
    for ref in [cfg.classifier.single.model, *fallbacks]:
        try:
            members.append(build(ref, cfg))
        except ClassifierError as e:
            errors.append(str(e))
    if not members:
        raise ClassifierError("; ".join(dict.fromkeys(errors)) or "분류 모델 설정이 비어 있습니다.")
    return FallbackClassifier(members, BudgetGate(cfg, store) if store is not None else None)


def build_parallel(config: ClassifierConfig | None = None) -> list[Classifier]:
    """합의에 쓸 모델 중 키가 있는 것. 2개 미만이면 합의를 낼 수 없으므로 빈 목록."""
    cfg = config or get_config()
    out: list[Classifier] = []
    for ref in dict.fromkeys(cfg.classifier.parallel.models):
        try:
            out.append(build(ref, cfg))
        except ClassifierError:
            continue
    return out if len(out) >= 2 else []


def build_reverify(config: ClassifierConfig | None = None) -> Classifier | None:
    """법적 재검증 모델. 설정이 없거나 키가 없으면 None (재검증 없이 사람 검토로 보낸다)."""
    cfg = config or get_config()
    if not cfg.classifier.legal_reverify:
        return None
    try:
        return build(cfg.classifier.legal_reverify, cfg)
    except ClassifierError:
        return None
