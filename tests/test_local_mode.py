"""local 모드: 서버 무저장 1회 분석과 SSE (설계서 v3 3.1, 11장)."""

import json

import fakeredis
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.analyze import analyze_stream, summarize
from app.services.budget_redis import RedisBudget
from classifiers.base import CallResult, Result, Usage
from classifiers.config import get_config
from collectors import registry
from collectors.base import CollectorError, CommentRaw, FetchResult, PostRaw

URL = "https://example.test/watch/1"


class FakeAdapter:
    name = platform = "fake"

    def __init__(self, n: int = 3, fail: bool = False) -> None:
        self.n, self.fail = n, fail
        self.last_units = 0

    def match(self, url: str) -> bool:
        return url.startswith("https://example.test/")

    def normalize_url(self, url: str) -> str:
        return url

    async def fetch(self, url, limit=None, on_progress=None) -> FetchResult:
        if self.fail:
            raise CollectorError("수집 실패")
        n = min(self.n, limit or self.n)
        bodies = ["좋아요", "꺼져라 쓰레기", "음"] * 10
        comments = [
            CommentRaw(
                external_id=f"c{i}",
                body=bodies[i],
                author_display=f"닉{i}",
                author_platform_id=f"P{i}",
            )
            for i in range(n)
        ]
        if on_progress:
            on_progress(n)
        return FetchResult(
            post=PostRaw(external_id="1", url=url, title="글"),
            comments=comments,
            limit_reached=self.n > n,
            complete=self.n <= n,
        )


class ScriptClassifier:
    """본문에 따라 판정. '꺼져' 가 있으면 모욕 플래그."""

    provider, model = "groq", "fake"

    async def classify_batch(self, items, context) -> CallResult:
        out = {}
        for i, text in enumerate(items):
            if "꺼져" in text:
                r = dict(
                    polarity="부정",
                    emotions=["혐오"],
                    intensity=3,
                    legal_flag="모욕",
                    legal_reason="경멸",
                    confidence=0.9,
                )
            elif "좋" in text:
                r = dict(polarity="긍정", emotions=["기쁨"], intensity=1, confidence=0.9)
            else:
                r = dict(polarity="중립", intensity=1, confidence=0.8)
            out[i] = Result(idx=i, **r)
        return CallResult(results=out, usage=Usage())


@pytest.fixture
def store():
    return RedisBudget(fakeredis.FakeAsyncRedis())


@pytest.fixture
def fake_adapter(monkeypatch):
    adapter = FakeAdapter()
    monkeypatch.setattr(
        registry,
        "resolve",
        lambda url: (
            adapter
            if adapter.match(url)
            else (_ for _ in ()).throw(registry.UnsupportedSiteError("미지원"))
        ),
    )
    return adapter


async def _collect(gen) -> list[tuple[str, object]]:
    return [e async for e in gen]


async def test_stream_sends_items_without_authors_except_flagged(fake_adapter, store) -> None:
    events = await _collect(analyze_stream(URL, store=store, classifier=ScriptClassifier()))
    kinds = [e for e, _ in events]
    assert kinds[0] == "progress" and "meta" in kinds and kinds[-1] == "done"

    items = [i for e, d in events if e == "items" for i in d]
    assert [i["external_id"] for i in items] == ["c0", "c1", "c2"]
    flagged = [i for i in items if i["classification"]["legal_flag"]]
    assert len(flagged) == 1 and flagged[0]["author"] == {"display": "닉1", "platform_id": "P1"}
    # 플래그 없는 항목에는 작성자 정보가 없다
    assert all("author" not in i for i in items if not i["classification"]["legal_flag"])

    done = events[-1][1]
    assert done["summary"]["polarity"] == {"긍정": 1, "부정": 1, "중립": 1}
    assert done["summary"]["legal_flags"] == {"모욕": 1}
    assert done["stopped"] is None and done["limit_reached"] is False
    # 일일 호출 수는 Redis 에 센다
    assert await store.get("groq_calls") == 1


async def test_limit_is_capped_by_server_setting(fake_adapter, store, monkeypatch) -> None:
    from app.core.config import settings

    fake_adapter.n = 30
    monkeypatch.setattr(settings, "MAX_ITEMS_PER_ANALYSIS", 4)
    events = await _collect(
        analyze_stream(URL, limit=999, store=store, classifier=ScriptClassifier())
    )
    meta = next(d for e, d in events if e == "meta")
    assert meta["total"] == 4 and meta["limit"] == 4 and meta["limit_reached"] is True


async def test_budget_exhausted_stops_with_partial_result(fake_adapter, store) -> None:
    cfg = get_config().model_copy(deep=True)
    cfg.budget.daily_calls["groq"] = 1
    cfg.classifier.batch_size = 2
    fake_adapter.n = 4
    events = await _collect(
        analyze_stream(URL, store=store, classifier=ScriptClassifier(), cfg=cfg)
    )
    items = [i for e, d in events if e == "items" for i in d]
    assert len(items) == 2  # 첫 배치만 처리
    assert events[-1][1]["stopped"] == "budget"


async def test_errors_are_sent_as_events(fake_adapter, store) -> None:
    events = await _collect(
        analyze_stream("https://nope.test/x", store=store, classifier=ScriptClassifier())
    )
    assert events == [("error", {"code": "UNSUPPORTED_SITE", "message": "미지원"})]
    fake_adapter.fail = True
    events = await _collect(analyze_stream(URL, store=store, classifier=ScriptClassifier()))
    assert events[-1] == ("error", {"code": "COLLECT_FAILED", "message": "수집 실패"})


async def test_missing_classifier_key_is_error_event(fake_adapter, store, monkeypatch) -> None:
    from classifiers import factory
    from classifiers.base import ClassifierError

    def boom(ref, cfg=None):
        raise ClassifierError("groq API 키가 설정되지 않았습니다.")

    monkeypatch.setattr(factory, "build", boom)
    events = await _collect(analyze_stream(URL, store=store))
    assert events == [
        (
            "error",
            {"code": "CLASSIFIER_UNAVAILABLE", "message": "groq API 키가 설정되지 않았습니다."},
        )
    ]


async def test_unexpected_error_ends_stream_with_event(fake_adapter, store) -> None:
    class Broken(ScriptClassifier):
        async def classify_batch(self, items, context):
            raise ValueError("버그")

    events = await _collect(analyze_stream(URL, store=store, classifier=Broken()))
    assert events[-1][0] == "error"


def test_summarize_empty() -> None:
    s = summarize([])
    assert s["classified"] == 0 and s["polarity"] == {"긍정": 0, "부정": 0, "중립": 0}


# ---- 라우터 --------------------------------------------------------------------------
@pytest.fixture
def local_client(monkeypatch, fake_adapter, store):
    async def fake_stream(url, limit=None):
        async for e in analyze_stream(url, limit, store=store, classifier=ScriptClassifier()):
            yield e

    from app.api.v1.endpoints import analyze as ep

    monkeypatch.setattr(ep, "analyze_stream", fake_stream)
    cfg = Settings(STORAGE_MODE="local")
    with TestClient(create_app(cfg)) as c:
        yield c


def test_local_mode_routes_and_sse(local_client) -> None:
    # db 모드 API 는 등록되지 않는다
    assert local_client.get("/api/v1/targets").status_code == 404
    assert local_client.post("/api/v1/auth/login", json={}).status_code == 404

    res = local_client.post("/api/v1/analyze/stream", json={"url": URL})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    blocks = [b for b in res.text.split("\n\n") if b.strip()]
    parsed = []
    for b in blocks:
        lines = dict(line.split(": ", 1) for line in b.splitlines())
        parsed.append((lines["event"], json.loads(lines["data"])))
    assert parsed[-1][0] == "done"
    assert "꺼져라" in res.text  # 한글이 그대로 전송됨 (ensure_ascii=False)


def test_db_mode_has_no_analyze_route(client) -> None:
    assert client.post("/api/v1/analyze/stream", json={"url": URL}).status_code == 404


def test_config_endpoint_local_mode(local_client) -> None:
    cfg = local_client.get("/api/v1/config").json()
    assert cfg["storage_mode"] == "local"
    assert cfg["auth_required"] is False and cfg["allow_signup"] is False
