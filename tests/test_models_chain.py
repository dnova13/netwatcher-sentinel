"""5단계 분류 모델: Claude·Ollama 어댑터, 폴백 체인, 예산 관문 (가짜 응답만 사용)."""

import json

import httpx
import httpx2
import pytest
import respx
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient

from app.core.masking import UnsafePayloadError
from classifiers.base import CallResult, ClassifierError, Context, RateLimitedError, Result, Usage
from classifiers.batch import BudgetExhaustedError
from classifiers.chain import PAID_USD, BudgetGate, FallbackClassifier
from classifiers.claude import FALLBACK_BETA, ClaudeClassifier
from classifiers.config import load_config
from classifiers.ollama import OllamaClassifier
from classifiers.prompt import strict_output_schema


def _row(idx: int, **kw) -> dict:
    base = {
        "idx": idx, "polarity": "부정", "emotions": ["분노"], "primary": "분노", "intensity": 2,
        "legal_flag": None, "legal_reason": None, "confidence": 0.9,
    }  # fmt: skip
    return {**base, **kw}


def _message(text: str, stop: str = "end_turn", model: str = "claude-opus-5-5") -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 45},
    }


def _claude(handler) -> ClaudeClassifier:
    client = AsyncAnthropic(
        api_key="test",
        max_retries=0,
        http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return ClaudeClassifier(model="claude-opus-5-5", api_key="test", prompt_version="v3",
                            client=client)  # fmt: skip


def test_strict_schema_lists_every_field_and_forbids_extras() -> None:
    row = strict_output_schema()["properties"]["results"]["items"]
    assert row["additionalProperties"] is False
    assert set(row["required"]) == set(row["properties"]) == set(_row(0))
    assert "모욕" in row["properties"]["legal_flag"]["anyOf"][0]["enum"]


async def test_claude_request_uses_structured_output_effort_and_fallback() -> None:
    sent: list = []

    def handler(request):
        sent.append(request)
        return httpx2.Response(200, json=_message(json.dumps({"results": [_row(0), _row(1)]})))

    clf = _claude(handler)
    # 마스킹은 배치 처리기가 하고, 어댑터는 마스킹이 빠진 본문이면 보내지 않는다
    with pytest.raises(UnsafePayloadError):
        await clf.classify_batch(["https://evil.example 링크"], Context("youtube", ""))
    assert sent == []
    res = await clf.classify_batch(["첫 댓글", "둘째"], Context("youtube", ""))
    body = json.loads(sent[0].content)
    assert sent[0].url.path == "/v1/messages"
    assert FALLBACK_BETA in sent[0].headers["anthropic-beta"]
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in body and "thinking" not in body
    assert sorted(res.results) == [0, 1] and res.usage.input_tokens == 120


async def test_claude_refusal_is_blocked_and_errors_are_mapped() -> None:
    clf = _claude(lambda r: httpx2.Response(200, json=_message("", stop="refusal")))
    assert (await clf.classify_batch(["a"], Context("youtube", ""))).blocked

    def err(status: int, kind: str):
        return lambda r: httpx2.Response(
            status, json={"type": "error", "error": {"type": kind, "message": "x"}}
        )  # noqa: E501

    with pytest.raises(RateLimitedError):
        await _claude(err(429, "rate_limit_error")).classify_batch(["a"], Context("youtube", ""))
    with pytest.raises(ClassifierError):
        await _claude(err(401, "authentication_error")).classify_batch(["a"], Context("yt", ""))


def test_claude_requires_key() -> None:
    with pytest.raises(ClassifierError, match="키"):
        ClaudeClassifier(model="claude-opus-5-5", api_key="")


@respx.mock
async def test_ollama_sends_schema_and_parses() -> None:
    route = respx.post("http://ollama.test/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "qwen3:8b",
                "message": {"content": json.dumps({"results": [_row(0)]})},
                "prompt_eval_count": 10,
                "eval_count": 5,
            },
        )  # fmt: skip
    )
    clf = OllamaClassifier("qwen3:8b", client=httpx.AsyncClient(base_url="http://ollama.test"))
    res = await clf.classify_batch(["a"], Context("youtube", ""))
    body = json.loads(route.calls[0].request.content)
    assert body["format"]["required"] == ["results"] and body["stream"] is False
    assert 0 in res.results and res.usage.output_tokens == 5
    route.mock(return_value=httpx.Response(404, json={"error": "model not found"}))
    with pytest.raises(ClassifierError, match="ollama pull"):
        await clf.classify_batch(["a"], Context("youtube", ""))


# ---- 폴백 체인·예산 -----------------------------------------------------------------
class Fake:
    def __init__(self, provider: str, model: str, fail: Exception | None = None) -> None:
        self.provider, self.model, self.fail, self.calls = provider, model, fail, 0

    async def classify_batch(self, items, context) -> CallResult:
        self.calls += 1
        if self.fail:
            raise self.fail
        r = Result(idx=0, polarity="중립", intensity=1, confidence=0.8)
        return CallResult(
            results={0: r}, usage=Usage(input_tokens=1_000_000, output_tokens=100_000)
        )


class MemStore:
    def __init__(self) -> None:
        self.v: dict[str, float] = {}

    async def get(self, key: str) -> float:
        return self.v.get(key, 0)

    async def add(self, key: str, amount: float) -> None:
        self.v[key] = self.v.get(key, 0) + amount

    async def try_consume(self, key: str, limit: float, amount: float = 1) -> bool:
        if self.v.get(key, 0) + amount > limit:
            return False
        self.v[key] = self.v.get(key, 0) + amount
        return True


def _cfg(**budget):
    cfg = load_config()
    return cfg.model_copy(update={"budget": cfg.budget.model_copy(update=budget)})


async def test_chain_falls_back_and_records_the_model_that_answered() -> None:
    first = Fake("groq", "a", RateLimitedError("429"))
    second = Fake("zai", "b")
    chain = FallbackClassifier([first, second], BudgetGate(_cfg(daily_calls={}), MemStore()))
    res = await chain.classify_batch(["x"], Context("youtube", ""))
    assert (res.usage.provider, res.usage.model) == ("zai", "b")
    await chain.classify_batch(["x"], Context("youtube", ""))
    assert first.calls == 1  # 한 번 실패한 모델은 이 작업에서 다시 부르지 않는다


async def test_daily_call_limit_moves_to_next_and_then_stops() -> None:
    store = MemStore()
    a, b = Fake("groq", "a"), Fake("zai", "b")
    chain = FallbackClassifier([a, b], BudgetGate(_cfg(daily_calls={"groq": 1, "zai": 1}), store))
    for _ in range(2):
        await chain.classify_batch(["x"], Context("youtube", ""))
    assert (a.calls, b.calls) == (1, 1)
    with pytest.raises(BudgetExhaustedError):
        await chain.classify_batch(["x"], Context("youtube", ""))


async def test_paid_models_need_price_and_stop_at_daily_dollar_limit() -> None:
    store = MemStore()
    paid = Fake("anthropic", "claude-opus-5-5")
    # 단가표에 없으면 비용을 알 수 없으므로 부르지 않는다
    no_price = FallbackClassifier([paid], BudgetGate(_cfg(daily_paid_usd=1.0, pricing={}), store))
    with pytest.raises(BudgetExhaustedError):
        await no_price.classify_batch(["x"], Context("youtube", ""))
    assert paid.calls == 0

    # 1M 입력 × $4 + 0.1M 출력 × $20 = $6 → 첫 호출 뒤 상한($5)을 넘었으니 다음은 막힌다
    gate = BudgetGate(
        _cfg(daily_paid_usd=5.0, pricing={"anthropic:claude-opus-5-5": (4.0, 20.0)}), store
    )
    res = await FallbackClassifier([paid], gate).classify_batch(["x"], Context("youtube", ""))
    assert res.usage.cost_usd == 6.0 and store.v[PAID_USD] == 6.0
    with pytest.raises(BudgetExhaustedError):
        await FallbackClassifier([paid], gate).classify_batch(["x"], Context("youtube", ""))


def test_default_chain_order_and_zai_options(monkeypatch) -> None:
    from app.core.config import settings
    from classifiers.config import load_config
    from classifiers.factory import build_chain

    cfg = load_config()
    for k in ("GROQ_API_KEY", "ZAI_API_KEY"):
        monkeypatch.setattr(settings, k, "k")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://ollama.test")
    chain = build_chain(cfg)
    assert [f"{m.provider}:{m.model}" for m in chain.members] == [
        "groq:openai/gpt-oss-120b",
        "zai:glm-4.7-flash",
        "zai:glm-4.5-flash",
        "ollama:qwen3:4b-instruct",
    ]
    assert chain.members[0].extra_body is None
    assert chain.members[1].extra_body == {"thinking": {"type": "disabled"}}
    # 서버 주소를 정하지 않았으면 이 PC 의 Ollama 를 예비로 부르지 않는다
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "")
    assert "ollama" not in {m.provider for m in build_chain(cfg).members}
