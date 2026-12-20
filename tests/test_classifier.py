import json

import httpx2
import pytest
from openai import AsyncOpenAI

from classifiers.base import (
    CallResult,
    Context,
    Item,
    RateLimitedError,
    Result,
    TooLargeError,
    Usage,
)
from classifiers.batch import classify_items
from classifiers.config import load_config, split_model_ref
from classifiers.factory import build
from classifiers.openai_compat import OpenAICompatClassifier, parse_results

GROQ_URL = "https://api.groq.com/openai/v1"


def _groq(handler) -> OpenAICompatClassifier:
    """openai SDK 3.x 는 httpx 가 아니라 httpx2 를 쓰므로 가짜 전송 계층을 직접 꽂는다."""
    cfg = load_config()
    client = AsyncOpenAI(
        base_url=GROQ_URL,
        api_key="test",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    real = build("groq:openai/gpt-oss-120b", cfg)
    return OpenAICompatClassifier(
        provider=real.provider,
        model=real.model,
        base_url=GROQ_URL,
        api_key="test",
        prompt_version=cfg.prompt_version,
        client=client,
    )


def _row(idx: int, **kw) -> dict:
    base = {
        "idx": idx,
        "polarity": "부정",
        "emotions": ["분노"],
        "primary": "분노",
        "intensity": 2,
        "legal_flag": None,
        "legal_reason": None,
        "confidence": 0.9,
    }
    return {**base, **kw}


# ---- 응답 파싱 ------------------------------------------------------------------
def test_parse_results_keeps_valid_rows_and_drops_bad_ones() -> None:
    text = (
        "```json\n"
        + json.dumps(
            {
                "results": [
                    _row(0),
                    _row(1, emotions=["없는태그"]),  # enum 위반 → 버림
                    _row(2, intensity=5),  # 범위 위반 → 버림
                    _row(
                        3, polarity="중립", emotions=["분노"], primary="분노"
                    ),  # 중립이면 감정 비움
                    _row(9),  # 범위 밖 idx → 버림
                ]
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    out = parse_results(text, n_items=4)
    assert set(out) == {0, 3}
    assert out[3].emotions == [] and out[3].primary is None


def test_result_consistency_rules() -> None:
    r = Result.model_validate(_row(0, emotions=["실망"], primary="분노"))
    assert r.emotions[0] == "분노"  # primary 는 emotions 에 포함
    r = Result.model_validate(_row(0, legal_flag=None, legal_reason="이유"))
    assert r.legal_reason is None


def test_model_ref_split_keeps_openrouter_suffix() -> None:
    assert split_model_ref("openrouter:qwen/qwen3:free") == ("openrouter", "qwen/qwen3:free")
    with pytest.raises(ValueError):
        split_model_ref("groq")


# ---- OpenAI 호환 분류기 (Groq) ------------------------------------------------------
async def test_groq_request_is_masked_and_parsed() -> None:
    requests: list = []

    def handler(request):
        requests.append(request)
        assert request.url.path.endswith("/chat/completions")
        return httpx2.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "openai/gpt-oss-120b",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "results": [
                                        _row(0),
                                        _row(1, polarity="긍정", emotions=["응원"], primary="응원"),
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 120, "total_tokens": 1020},
            },
        )

    clf = _groq(handler)
    items = [
        Item(key=(1, 1), text="이 사람 진짜 화나네 https://evil.example/x"),
        Item(key=(2, 1), text="힘내세요 010-1111-2222"),
    ]
    run = await classify_items(clf, items, Context("youtube", "영상 제목 www.site.kr"))

    body = json.loads(requests[0].content)
    sent = json.dumps(body, ensure_ascii=False)
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    for leak in ["evil.example", "1111", "site.kr"]:
        assert leak not in sent  # 원칙 4: 외부로 식별자를 보내지 않음
    assert "[URL]" in sent and "[PHONE]" in sent

    assert run.stopped is None
    assert {o.key: o.result.polarity for o in run.outcomes} == {(1, 1): "부정", (2, 1): "긍정"}
    assert run.outcomes[0].usage.input_tokens == 900
    assert run.outcomes[0].usage.model_version == "openai/gpt-oss-120b"


async def test_groq_429_is_rate_limited() -> None:
    clf = _groq(lambda request: httpx2.Response(429, json={"error": {"message": "rate limit"}}))
    with pytest.raises(RateLimitedError):
        await clf.classify_batch(["a"], Context("youtube", ""))


# ---- 배치 처리 -------------------------------------------------------------------
class FakeClassifier:
    provider = "fake"
    model = "fake-1"

    def __init__(self, script):
        self.script = list(script)  # 호출마다 꺼내 쓸 (results, blocked) 또는 예외
        self.calls: list[list[str]] = []

    async def classify_batch(self, items, context):
        self.calls.append(items)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        idxs, blocked = step
        return CallResult(
            results={i: Result.model_validate(_row(i)) for i in idxs if i < len(items)},
            blocked=blocked,
            usage=Usage(input_tokens=10),
        )


def _items(n: int) -> list[Item]:
    return [Item(key=(i, 1), text=f"댓글 {i}") for i in range(n)]


async def test_missing_results_are_retried_one_by_one() -> None:
    # 1차: 3개 중 idx 1 누락 → 단건 재요청 성공
    clf = FakeClassifier([([0, 2], False), ([0], False)])
    run = await classify_items(clf, _items(3), Context("youtube", ""), batch_size=25)
    assert sorted(o.key for o in run.outcomes if o.status == "ok") == [(0, 1), (1, 1), (2, 1)]
    assert clf.calls[1] == ["댓글 1"]


async def test_batches_split_by_size_and_blocked_items_recorded() -> None:
    # 배치 2개(25+5). 둘째 배치가 통째로 차단 → 5건 단건 확인, 그중 1건만 차단 유지
    script = [(list(range(25)), False), ([], True)]
    script += [([0], False)] * 4 + [([], True)]
    clf = FakeClassifier(script)
    run = await classify_items(clf, _items(30), Context("youtube", ""), batch_size=25)
    statuses = [o.status for o in run.outcomes]
    assert statuses.count("ok") == 29 and statuses.count("blocked") == 1
    assert len(clf.calls[0]) == 25 and len(clf.calls[1]) == 5


async def test_budget_stop_keeps_finished_batches() -> None:
    clf = FakeClassifier([(list(range(25)), False)])
    allowed = iter([True, False])

    async def before_call() -> bool:
        return next(allowed)

    run = await classify_items(clf, _items(40), Context("youtube", ""), 25, before_call)
    assert run.stopped == "budget"
    assert len(run.outcomes) == 25  # 첫 배치 결과는 살아 있음


async def test_rate_limit_stop_keeps_finished_batches() -> None:
    clf = FakeClassifier([(list(range(25)), False), RateLimitedError("429")])
    run = await classify_items(clf, _items(40), Context("youtube", ""), batch_size=25)
    assert run.stopped == "rate_limited"
    assert len(run.outcomes) == 25


async def test_too_large_request_moves_only_that_batch_to_next_model() -> None:
    """Groq 가 413 으로 거절하면 그 묶음만 다음 모델이 맡고, 다음 묶음은 다시 Groq 부터 부른다."""
    from classifiers.chain import FallbackClassifier

    sizes = []

    def handler(req):
        n = req.content.decode().count("긴 댓글")
        sizes.append(n)
        if n > 1:
            return httpx2.Response(413, json={"error": {"message": "Request too large"}})
        return httpx2.Response(500, json={})

    class Next:
        provider, model = "zai", "next"

        async def classify_batch(self, items, context):
            row = dict(polarity="중립", emotions=[], intensity=1, confidence=0.9)
            return CallResult(results={i: Result(idx=i, **row) for i in range(len(items))})

    chain = FallbackClassifier([_groq(handler), Next()])
    items = [Item(key=(i, 1), text="긴 댓글") for i in range(4)]
    run = await classify_items(chain, items, Context("test", ""), 2)
    assert run.stopped is None and [o.status for o in run.outcomes] == ["ok"] * 4
    assert sizes == [2, 2]  # 두 묶음 모두 Groq 를 먼저 불렀다


async def test_too_large_batch_is_split_when_no_other_model() -> None:
    class Small:
        provider, model = "groq", "small"

        async def classify_batch(self, items, context):
            if len(items) > 1 or "너무" in items[0]:
                raise TooLargeError("413")
            row = dict(polarity="중립", emotions=[], intensity=1, confidence=0.9)
            return CallResult(results={0: Result(idx=0, **row)})

    items = [Item(key=(i, 1), text=s) for i, s in enumerate(["가", "나", "너무 긴 글"])]
    run = await classify_items(Small(), items, Context("test", ""), 25)
    assert run.stopped is None
    assert [(o.key[0], o.status) for o in run.outcomes] == [(0, "ok"), (1, "ok"), (2, "error")]
