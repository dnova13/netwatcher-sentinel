"""local 모드: 뒤에서 도는 1회 분석, 서버 무저장 (설계서 v3 3.1, 11장)."""

import asyncio
import os
import subprocess
import sys
import time

import fakeredis
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.main import create_app
from app.services import analyze_jobs
from app.services.analyze import analyze_pasted, analyze_stream, summarize
from app.services.analyze_jobs import JobStore, TooManyJobsError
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
    assert done["models"] == {"groq:fake": 3} and done["seconds"] >= 0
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


async def test_rate_limit_waits_then_calls_the_model_again(
    fake_adapter, store, monkeypatch
) -> None:
    """429 를 받으면 기다렸다가 같은 모델을 다시 부르고 끝까지 분석한다."""
    from app.services import analyze
    from classifiers.base import RateLimitedError

    class Busy(ScriptClassifier):
        calls = 0

        async def classify_batch(self, items, context):
            self.calls += 1
            if self.calls == 1:
                raise RateLimitedError("429")
            return await super().classify_batch(items, context)

    monkeypatch.setattr(analyze, "RATE_LIMIT_WAITS", (0, 0))
    clf = Busy()
    events = await _collect(analyze_stream(URL, store=store, classifier=clf))
    assert clf.calls == 2
    assert len([i for e, d in events if e == "items" for i in d]) == 3
    assert events[-1][1]["stopped"] is None


async def test_lasting_rate_limit_is_not_reported_as_daily_budget(
    fake_adapter, store, monkeypatch
) -> None:
    from app.services import analyze
    from classifiers.base import RateLimitedError

    class AlwaysBusy(ScriptClassifier):
        calls = 0

        async def classify_batch(self, items, context):
            self.calls += 1
            raise RateLimitedError("429")

    monkeypatch.setattr(analyze, "RATE_LIMIT_WAITS", (0, 0))
    monkeypatch.setattr(analyze, "SINGLE_EXTRA_WAITS", (0,))
    clf = AlwaysBusy()
    events = await _collect(analyze_stream(URL, store=store, classifier=clf))
    assert clf.calls == 4  # 첫 시도 + 기다린 뒤 2번 + 하나만 쓸 때 더 기다리는 1번
    assert events[-1][1]["stopped"] == "rate_limited"


async def test_setup_error_does_not_wait(fake_adapter, store) -> None:
    """키가 틀린 경우처럼 기다려도 소용없는 실패는 바로 멈춘다."""
    from classifiers.base import ClassifierError

    class BadKey(ScriptClassifier):
        async def classify_batch(self, items, context):
            raise ClassifierError("인증 실패")

    events = await _collect(analyze_stream(URL, store=store, classifier=BadKey()))
    assert not [d for e, d in events if e == "progress" and d["stage"] == "waiting"]
    assert events[-1][1]["stopped"] == "error"
    assert "인증 실패" in events[-1][1]["stop_detail"]


async def test_errors_are_sent_as_events(fake_adapter, store) -> None:
    events = await _collect(
        analyze_stream("https://nope.test/x", store=store, classifier=ScriptClassifier())
    )
    assert events == [
        ("error", {"code": "UNSUPPORTED_SITE", "message": "미지원", "reason": "unsupported_page"})
    ]
    fake_adapter.fail = True
    events = await _collect(analyze_stream(URL, store=store, classifier=ScriptClassifier()))
    assert events[-1] == (
        "error",
        {"code": "COLLECT_FAILED", "message": "수집 실패", "reason": "other"},
    )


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


def _start(client, path: str, body: dict) -> str:
    res = client.post(f"/api/v1/analyze/{path}", json=body)
    assert res.status_code == 202
    return res.json()["job_id"]


def _finish(client, job_id: str) -> dict:
    for _ in range(200):
        state = client.get(f"/api/v1/analyze/jobs/{job_id}").json()
        if state["finished"]:
            return state
        time.sleep(0.02)
    pytest.fail("분석이 끝나지 않았다")


def test_local_mode_routes_and_jobs(local_client) -> None:
    # db 모드 API 는 등록되지 않는다
    assert local_client.get("/api/v1/targets").status_code == 404
    assert local_client.post("/api/v1/auth/login", json={}).status_code == 404

    job_id = _start(local_client, "jobs", {"url": URL})
    state = _finish(local_client, job_id)
    kinds = [e["event"] for e in state["events"]]
    assert kinds[0] == "meta" and kinds[-1] == "done"
    assert state["progress"] == {"stage": "classify", "done": 3, "total": 3}
    # 새로고침한 브라우저는 처음부터 다시 받고, 계속 보던 브라우저는 뒤만 받는다
    assert _finish(local_client, job_id) == state
    rest = local_client.get(f"/api/v1/analyze/jobs/{job_id}?after={state['next'] - 1}").json()
    assert [e["event"] for e in rest["events"]] == ["done"]
    # 받아 가면 서버에서 지운다
    assert local_client.delete(f"/api/v1/analyze/jobs/{job_id}").status_code == 204
    assert local_client.get(f"/api/v1/analyze/jobs/{job_id}").status_code == 404
    assert local_client.delete(f"/api/v1/analyze/jobs/{job_id}").status_code == 404


async def test_cancel_stops_the_job_and_the_fetch(fake_adapter, store, monkeypatch) -> None:
    started, stopped = asyncio.Event(), asyncio.Event()

    async def slow(url, limit=None, on_progress=None):
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    monkeypatch.setattr(fake_adapter, "fetch", slow)
    jobs = JobStore()
    job_id = jobs.start(analyze_stream(URL, store=store, classifier=ScriptClassifier()), "a")
    await asyncio.wait_for(started.wait(), 2)
    assert jobs.read(job_id)["finished"] is False
    jobs.remove(job_id)
    await asyncio.wait_for(stopped.wait(), 2)
    with pytest.raises(NotFoundError):
        jobs.read(job_id)


def test_one_analysis_per_ip(local_client, fake_adapter, monkeypatch) -> None:
    async def slow(url, limit=None, on_progress=None):
        await asyncio.sleep(60)

    monkeypatch.setattr(fake_adapter, "fetch", slow)
    with TestClient(local_client.app, client=("127.0.0.1", 1)) as pc:
        job_id = _start(pc, "jobs", {"url": URL})
        # 같은 PC 에서는 주소 표기가 달라도, 붙여넣기여도 새로 시작하지 못한다
        same = TestClient(local_client.app, client=("::1", 2))
        res = same.post("/api/v1/analyze/jobs", json={"url": URL})
        assert res.status_code == 409 and res.json()["code"] == "ALREADY_RUNNING"
        body = {"items": [{"id": "a", "body": "좋아요"}]}
        assert same.post("/api/v1/analyze/jobs/paste", json=body).status_code == 409
        # 취소하면 바로 다시 시작할 수 있다
        assert pc.delete(f"/api/v1/analyze/jobs/{job_id}").status_code == 204
        _start(pc, "jobs", {"url": URL})


@pytest.mark.parametrize(
    ("host", "expected"),
    [("127.0.0.1", "loopback"), ("::1", "loopback"), ("::ffff:10.0.0.5", "10.0.0.5")],
)
def test_client_ip(host, expected) -> None:
    from starlette.requests import Request

    from app.api.deps import client_ip

    assert client_ip(Request({"type": "http", "client": (host, 1)})) == expected


async def test_jobs_expire_and_are_limited(monkeypatch) -> None:
    async def quick():
        yield ("done", {})

    async def forever():
        await asyncio.sleep(60)
        yield ("done", {})

    async def broken():
        yield ("meta", {})
        raise ValueError("버그")

    async def settle(check) -> None:
        for _ in range(100):
            if check():
                return
            await asyncio.sleep(0.01)
        pytest.fail("기다려도 바뀌지 않았다")

    jobs = JobStore()
    bad = jobs.start(broken(), "a")
    await settle(lambda: jobs.read(bad)["finished"])
    assert jobs.read(bad)["events"][-1]["event"] == "error"

    monkeypatch.setattr(analyze_jobs, "MAX_KEPT", 1)
    new = jobs.start(quick(), "a")
    await settle(lambda: jobs.read(new)["finished"])
    with pytest.raises(NotFoundError):  # 받아 가지 않은 오래된 결과부터 지운다
        jobs.read(bad)

    monkeypatch.setattr(analyze_jobs, "KEEP_SECONDS", 0)
    gone = jobs.start(quick(), "a")
    await settle(lambda: gone not in jobs._jobs)

    monkeypatch.setattr(analyze_jobs, "MAX_RUNNING", 1)
    jobs.start(forever(), "a")
    with pytest.raises(TooManyJobsError):
        jobs.start(forever(), "b")
    await jobs.close()


def test_db_mode_has_no_analyze_route(client) -> None:
    assert client.post("/api/v1/analyze/jobs", json={"url": URL}).status_code == 404


def test_config_endpoint_local_mode(local_client) -> None:
    cfg = local_client.get("/api/v1/config").json()
    assert cfg["storage_mode"] == "local"
    assert cfg["auth_required"] is False and cfg["allow_signup"] is False


# ---- 댓글 붙여넣기 ----------------------------------------------------------------------
PASTE = "https://gall.dcinside.com/board/view/?id=x&no=1"


async def test_pasted_comments_are_classified_without_fetching(store, monkeypatch) -> None:
    """자동 수집이 꺼져 있어도 되고, 어댑터를 찾지도 않는다."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "AUTO_COLLECT", False)
    monkeypatch.setattr(registry, "by_name", lambda n: pytest.fail("수집하면 안 된다"))
    monkeypatch.setattr(registry, "get_adapters", lambda: pytest.fail("수집하면 안 된다"))
    items = [
        CommentRaw("a", "좋아요", author_display="닉1"),
        CommentRaw("b", "꺼져라 쓰레기", author_display="닉2"),
    ]
    events = await _collect(
        analyze_pasted(PASTE, "글", items, store=store, classifier=ScriptClassifier())
    )
    meta = next(d for e, d in events if e == "meta")
    assert meta["platform"] == "dc" and meta["post"]["title"] == "글" and meta["total"] == 2
    sent = [i for e, d in events if e == "items" for i in d]
    assert "author" not in sent[0] and sent[1]["author"]["display"] == "닉2"
    assert sent[0]["url"] == PASTE
    assert events[-1][0] == "done"


async def test_pasted_without_link(store) -> None:
    items = [CommentRaw("a", "좋아요")]
    events = await _collect(
        analyze_pasted(None, None, items, store=store, classifier=ScriptClassifier())
    )
    meta = next(d for e, d in events if e == "meta")
    assert meta["url"] is None and meta["post"]["url"] is None and meta["platform"] == "manual"
    sent = next(d for e, d in events if e == "items")
    assert sent[0]["url"] is None and events[-1][0] == "done"


async def test_pasted_rejects_bad_link_and_too_many(store, monkeypatch) -> None:
    from app.core.config import settings

    one = [CommentRaw("a", "좋아요")]
    bad = await _collect(
        analyze_pasted("javascript:alert(1)", None, one, store=store, classifier=ScriptClassifier())
    )
    assert bad[0][1]["code"] == "INVALID_LINK"
    monkeypatch.setattr(settings, "MAX_ITEMS_PER_ANALYSIS", 1)
    many = await _collect(
        analyze_pasted(PASTE, None, one * 2, store=store, classifier=ScriptClassifier())
    )
    assert [e for e, _ in many] == ["error"] and many[0][1]["code"] == "TOO_MANY"


def test_paste_route(local_client, monkeypatch, store) -> None:
    from app.api.v1.endpoints import analyze as ep

    monkeypatch.setattr(
        ep,
        "analyze_pasted",
        lambda u, t, i, k: analyze_pasted(u, t, i, k, store=store, classifier=ScriptClassifier()),
    )
    body = {"url": PASTE, "items": [{"id": "a", "body": "좋아요", "author": None}]}
    path = "/api/v1/analyze/jobs/paste"
    state = _finish(local_client, _start(local_client, "jobs/paste", body))
    assert state["events"][-1]["event"] == "done"
    assert local_client.post(path, json={**body, "items": []}).status_code == 422

    link = "https://gall.dcinside.com/board/view/?id=x&no=7"
    post = {"id": "p", "body": "좋은 글", "url": link}
    body = {**body, "kind": "post", "items": [post]}
    state = _finish(local_client, _start(local_client, "jobs/paste", body))
    item = next(e["data"][0] for e in state["events"] if e["event"] == "items")
    assert item["kind"] == "post" and item["url"] == link
    bad = {**body, "items": [{**post, "url": "javascript:alert(1)"}]}
    assert local_client.post(path, json=bad).status_code == 422


@pytest.mark.parametrize(
    ("url", "text", "reason"),
    [
        ("https://youtu.be/dQw4w9WgXcQ", "API 키", "api_key"),
        ("https://www.fmkorea.com/123", "robots.txt", "robots_site"),
        ("https://www.youtube.com/@channel", "영상", "unsupported_page"),
        ("https://blog.example.com/1", "아직", "unknown_site"),
    ],
)
async def test_unreadable_sites_explain_why(store, monkeypatch, url, text, reason) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "YOUTUBE_API_KEY", "")
    events = await _collect(analyze_stream(url, store=store, classifier=ScriptClassifier()))
    assert [e for e, _ in events] == ["error"]
    error = events[0][1]
    assert error["code"] == "UNSUPPORTED_SITE"
    assert text in error["message"] and error["reason"] == reason


async def test_link_analysis_works_while_auto_collect_is_off(
    fake_adapter, store, monkeypatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "AUTO_COLLECT", False)
    events = await _collect(analyze_stream(URL, store=store, classifier=ScriptClassifier()))
    assert events[-1][0] == "done"


def test_auto_collect_off_stops_registration(client, monkeypatch) -> None:
    from app.core.config import settings
    from tests.conftest import login

    headers = login(client)
    monkeypatch.setattr(settings, "AUTO_COLLECT", False)
    for path in ("targets", "sites"):
        res = client.post(
            f"/api/v1/{path}", json={"url": "https://youtu.be/dQw4w9WgXcQ"}, headers=headers
        )
        assert res.status_code == 422 and "자동 수집을 꺼" in res.json()["message"]


async def test_auto_collect_off_stops_worker(monkeypatch) -> None:
    from app.core.config import settings
    from autocollect import collect

    monkeypatch.setattr(settings, "AUTO_COLLECT", False)
    assert await collect._collect(1) == {"skipped": "auto_collect_off"}


def test_auto_collect_module_is_not_loaded_while_off() -> None:
    """꺼져 있으면 API·워커·스케줄러가 autocollect 폴더를 불러오지 않는다."""
    code = (
        "import sys, app.main, workers.scheduler, workers.run_worker, workers.classify\n"
        "print([m for m in sys.modules if m.startswith('autocollect')])"
    )
    for mode in ("db", "local"):
        env = {**os.environ, "AUTO_COLLECT": "false", "STORAGE_MODE": mode}
        out = subprocess.run(
            [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
        )
        assert out.returncode == 0, out.stderr[-500:]
        assert out.stdout.strip().splitlines()[-1] == "[]"
