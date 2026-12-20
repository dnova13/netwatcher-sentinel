"""작업(workers) 통합 테스트: 링크 등록 → 수집 작업 → 분류 작업 → 통계.

YouTube 는 respx 로, LLM 은 가짜 분류기로 대체한다.
큐(Redis)에는 넣지 않고 작업 함수를 직접 호출한다.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.models import ClassificationFinal, LegalCandidate, ReviewQueue, WatchTarget
from app.schemas.target import TargetCreate
from app.services import budget, query
from app.services.target import TargetService
from autocollect import collect, jobs, policy
from classifiers.base import CallResult, ClassifierError, Result, Usage
from collectors.youtube import API_BASE
from tests.conftest import make_user
from workers import classify as classify_job
from workers import queues

VID = "dQw4w9WgXcQ"


def _yt_comment(cid: str, text: str) -> dict:
    return {
        "id": cid,
        "snippet": {
            "textDisplay": text,
            "authorDisplayName": f"닉-{cid}",
            "authorChannelId": {"value": f"UC{cid:0>22}"},
            "publishedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        },
    }


def _mock_youtube(comments: list[tuple[str, str]]) -> None:
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "snippet": {
                            "title": "테스트 영상",
                            "description": "설명 https://link.example",
                            "publishedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                        }
                    }
                ]
            },
        )
    )
    respx.get(f"{API_BASE}/commentThreads").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {"snippet": {"topLevelComment": _yt_comment(c, t), "totalReplyCount": 0}}
                    for c, t in comments
                ]
            },
        )
    )


class KeywordClassifier:
    """'싫' 이 들어가면 부정, '꺼져' 는 모욕 플래그, 나머지는 긍정."""

    provider = "groq"
    model = "fake"

    def __init__(self) -> None:
        self.sent: list[list[str]] = []

    async def classify_batch(self, items, context):
        self.sent.append(items)
        out = {}
        for i, t in enumerate(items):
            if "꺼져" in t:
                row = dict(polarity="부정", emotions=["혐오"], legal_flag="모욕")
            elif "싫" in t:
                row = dict(polarity="부정", emotions=["불만"])
            else:
                row = dict(polarity="긍정", emotions=["응원"])
            out[i] = Result(idx=i, intensity=2, confidence=0.9, **row)
        return CallResult(results=out, usage=Usage(input_tokens=50, model_version="fake-1"))


@respx.mock
async def test_collect_then_classify_end_to_end(session, monkeypatch) -> None:
    enqueued: list[int] = []
    monkeypatch.setattr(queues, "enqueue_classify", lambda post_id: enqueued.append(post_id))
    evidence_jobs: list[int] = []
    monkeypatch.setattr(queues, "enqueue_evidence", lambda cid: evidence_jobs.append(cid))
    fake = KeywordClassifier()

    def build(ref, cfg=None):
        # single(Groq) 만 가짜로 두고, 폴백(Z.ai)·재검증(Claude)은 키가 없는 것처럼 만든다
        if ref.startswith("groq:"):
            return fake
        raise ClassifierError(f"{ref} 키 없음")

    monkeypatch.setattr(classify_job.factory, "build", build)

    user = await make_user(session)
    target, _ = await TargetService(session, user.id).create(
        TargetCreate(url=f"https://youtu.be/{VID}")
    )
    _mock_youtube([("a", "힘내세요"), ("b", "이건 좀 싫네요"), ("c", "꺼져라 진짜")])

    # 1) 수집 작업
    summary = await collect._collect(target.id)
    assert summary["new"] == 3 and summary["units"] == 2
    assert enqueued == [summary["post_id"]]
    await session.refresh(target)
    assert target.last_error is None and target.next_poll_at > datetime.now(UTC)
    assert await budget.get(session, budget.YOUTUBE_UNITS) == 2

    # 2) 분류 작업
    totals = await classify_job._classify(summary["post_id"])
    assert totals == {"ok": 3, "blocked": 0, "error": 0, "review": 1, "candidates": 1}
    assert "https://link.example" not in str(fake.sent)  # 맥락의 URL 도 마스킹
    assert await budget.get(session, "groq_calls") == 1  # 3건을 배치 1번으로

    finals = await session.execute(select(func.count()).select_from(ClassificationFinal))
    assert finals.scalar_one() == 3
    rq = (await session.execute(select(ReviewQueue.reason))).scalars().all()
    assert rq == ["legal"]

    # 법적 플래그 건은 법적 검토로 복사되고 증거 작업이 등록된다 (작성자 원본·본문 스냅샷 포함)
    cand = (await session.execute(select(LegalCandidate))).scalar_one()
    assert evidence_jobs == [cand.id]
    assert cand.flag == "모욕" and cand.body_snapshot == "꺼져라 진짜"
    assert cand.author_display == "닉-c" and cand.author_platform_id == f"UC{'c':0>22}"
    assert cand.owner_id == user.id and cand.target_id == target.id and cand.platform == "youtube"
    assert cand.comment_url.endswith("&lc=c") and cand.evidence_status == "pending"

    # 3) 다시 돌려도 이미 분류된 건은 호출하지 않고, 후보도 다시 만들지 않는다
    again = await classify_job._classify(summary["post_id"])
    assert again["ok"] == 0 and len(fake.sent) == 1 and again["candidates"] == 0

    stats = await query.sentiment_stats(session, user.id, post_id=summary["post_id"])
    assert stats.polarity == {"긍정": 1, "부정": 2, "중립": 0}
    assert stats.legal_flags == {"모욕": 1}


@respx.mock
async def test_collect_failure_and_quota_are_recorded(session, monkeypatch) -> None:
    monkeypatch.setattr(queues, "enqueue_classify", lambda post_id: None)
    user = await make_user(session)
    target, _ = await TargetService(session, user.id).create(
        TargetCreate(url=f"https://youtu.be/{VID}")
    )

    # 댓글 비활성화 영상 → 오류 기록, 다음 주기에 재시도
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(200, json={"items": [{"snippet": {"title": "t"}}]})
    )
    respx.get(f"{API_BASE}/commentThreads").mock(
        return_value=httpx.Response(
            403, json={"error": {"errors": [{"reason": "commentsDisabled"}]}}
        )
    )
    res = await collect._collect(target.id)
    assert "비활성화" in res["error"]
    await session.refresh(target)
    assert "비활성화" in target.last_error and target.active

    # 쿼터가 거의 다 찼으면 호출하지 않고 다음 초기화 시각으로 미룬다
    await budget.add(session, budget.YOUTUBE_UNITS, 9_990)
    await session.commit()
    res = await collect._collect(target.id)
    assert res == {"skipped": "quota"}
    await session.refresh(target)
    assert target.next_poll_at >= budget.next_reset(budget.YOUTUBE_UNITS) - timedelta(minutes=1)


async def test_queue_failure_does_not_fail_classification(session, monkeypatch) -> None:
    """증거 작업을 큐에 못 넣어도 분류는 끝나고, 나머지 후보도 등록을 시도한다."""
    import uuid

    from app.services.classification import pending_items, save_outcomes
    from app.services.ingest import ingest
    from classifiers.batch import Outcome
    from collectors.base import CommentRaw, FetchResult, PostRaw
    from tests.conftest import make_target

    user = await make_user(session)
    target, src = await make_target(session, user.id)
    post = PostRaw(external_id=VID, url=f"https://www.youtube.com/watch?v={VID}", title="t")
    raws = [CommentRaw(external_id=c, body=f"꺼져 {c}") for c in ("a", "b")]
    st = await ingest(session, src, FetchResult(post=post, comments=raws), target.id)
    flagged = Result(idx=0, polarity="부정", intensity=3, legal_flag="모욕", confidence=0.9)
    items = await pending_items(session, st.post_id)
    outcomes = [Outcome(i.key, "ok", flagged, uuid.uuid4(), Usage()) for i in items]
    await save_outcomes(session, outcomes, "groq", "m", "v3")
    await session.commit()

    tried: list[int] = []

    def queue_down(cid: int) -> bool:
        tried.append(cid)
        raise ConnectionError("redis")

    monkeypatch.setattr(queues, "enqueue_evidence", queue_down)
    monkeypatch.setattr(classify_job.factory, "build_chain", lambda cfg, s: KeywordClassifier())
    monkeypatch.setattr(classify_job.factory, "build_reverify", lambda cfg: None)
    totals = await classify_job._classify(st.post_id)
    assert totals["candidates"] == 2 and len(tried) == 2


def test_next_interval_policy() -> None:
    now = datetime.now(UTC)
    base, hour = timedelta(minutes=10), timedelta(hours=1)
    assert policy.next_interval(base, now - timedelta(hours=5), now) == hour  # 최소 1시간
    assert policy.next_interval(base, None, now) == hour  # 게시판은 작성일이 없다
    assert policy.next_interval(timedelta(hours=3), None, now) == timedelta(hours=3)
    assert policy.next_interval(base, now - timedelta(days=20), now) == timedelta(hours=6)
    assert policy.next_interval(base, now - timedelta(days=90), now) is None  # 감시 중단


async def test_dc_is_never_collected_automatically(session) -> None:
    from app.services.ingest import get_or_create_source
    from app.services.target import UnsupportedSiteError

    user = await make_user(session)
    url = "https://gall.dcinside.com/board/lists/?id=testgall"
    with pytest.raises(UnsupportedSiteError, match="자동으로 수집하지 않습니다"):
        await TargetService(session, user.id).create(TargetCreate(url=url))
    # 규칙이 생기기 전에 등록해 둔 대상도 접속하지 않고 감시를 끈다
    source = await get_or_create_source(session, "dcinside", "dc", None)
    target = WatchTarget(
        owner_id=user.id, created_by=user.id, source_id=source.id, kind="board",
        url=url, normalized_url=url,
    )  # fmt: skip
    session.add(target)
    await session.commit()
    assert await collect._collect(target.id) == {"skipped": "manual_only"}
    await session.refresh(target)
    assert target.active is False and "DC" in target.last_error


async def test_inactive_target_is_skipped(session) -> None:
    user = await make_user(session)
    target, _ = await TargetService(session, user.id).create(
        TargetCreate(url=f"https://youtu.be/{VID}")
    )
    target.active = False
    await session.commit()
    assert await collect._collect(target.id) == {"skipped": "inactive"}
    assert (await session.get(WatchTarget, target.id)).last_polled_at is None


def test_job_ids_are_valid_for_rq() -> None:
    from rq.job import validate_job_id

    validate_job_id(jobs.collect_job_id(12))
    validate_job_id(queues.classify_job_id(34))


def test_enqueue_once_skips_duplicates(monkeypatch) -> None:
    """실제 Redis 에 넣고, 같은 ID 가 대기 중이면 다시 넣지 않는지 확인한 뒤 지운다."""
    import pytest
    from redis.exceptions import ConnectionError as RedisConnectionError

    try:
        queues.redis_conn().ping()
    except RedisConnectionError:
        pytest.skip("Redis 에 연결할 수 없습니다 (docker compose up -d redis)")
    q = queues.queue("test-only")
    monkeypatch.setattr(queues, "queue", lambda name: q)
    job_id = "collect-test-dup"
    try:
        assert queues.enqueue_once("test-only", "autocollect.collect.collect_target", job_id, 1)
        assert not queues.enqueue_once("test-only", "autocollect.collect.collect_target", job_id, 1)
    finally:
        q.empty()


RULI_BOARD = "https://bbs.ruliweb.com/community/board/300143"


def _ruli_board_html(ids) -> str:
    rows = "".join(
        f'<tr class="table_body blocktarget"><td class="id">{i}</td><td class="subject">'
        f'<a class="subject_link" href="#">제목 {i} 좋네요</a></td><td class="writer">가짜{i}</td>'
        f'<td class="time">26.12.18</td></tr>'
        for i in ids
    )
    return (
        f'<html><head><meta property="og:title" content="가짜 게시판"></head><table>{rows}</table>'
    )


@respx.mock
async def test_board_target_collects_posts_and_handles_block_and_robots(
    session, monkeypatch
) -> None:
    from app.core.config import settings
    from app.models import AnalysisRun, Comment

    monkeypatch.setattr(settings, "HTTP_REQUEST_INTERVAL", 0)
    monkeypatch.setattr(settings, "BOARD_INCLUDE_BODY", False)
    monkeypatch.setattr(queues, "enqueue_classify", lambda post_id: None)
    user = await make_user(session)
    target, _ = await TargetService(session, user.id).create(TargetCreate(url=RULI_BOARD))
    assert target.kind == "board"

    robots = respx.get("https://bbs.ruliweb.com/robots.txt")
    robots.mock(return_value=httpx.Response(200, text="User-agent: *\nAllow: /"))
    board = respx.get(RULI_BOARD)
    board.side_effect = [
        httpx.Response(200, text=_ruli_board_html([3, 2, 1])),
        httpx.Response(200, text=_ruli_board_html([])),
    ]

    # 1) 정상 수집: 게시판 글이 kind=post 로 저장되고 분석 기록이 남는다
    summary = await collect._collect(target.id)
    assert summary["new"] == 3 and summary["limit_reached"] is False
    rows = (await session.execute(select(Comment.kind, Comment.url, Comment.body))).all()
    assert {r.kind for r in rows} == {"post"}
    assert f"{RULI_BOARD}/read/3" in {r.url for r in rows}
    run = (await session.execute(select(AnalysisRun))).scalar_one()
    assert run.status == "ok" and run.item_count == 3

    # 2) 차단(403): 우회하지 않고 6시간 뒤로 미룬다
    board.side_effect = [httpx.Response(403)]
    res = await collect._collect(target.id)
    assert "차단" in res["error"]
    await session.refresh(target)
    assert target.active and target.next_poll_at > datetime.now(UTC) + timedelta(hours=5)

    # 3) robots.txt 가 막으면 감시를 끈다 (새 클라이언트가 robots.txt 를 다시 받는다)
    robots.mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /"))
    res = await collect._collect(target.id)
    assert "robots.txt" in res["error"]
    await session.refresh(target)
    assert target.active is False


async def test_classify_saves_before_time_limit(session, monkeypatch) -> None:
    """시간이 다 되면 그때까지의 결과를 저장하고 끝낸다. 남은 건은 다음 작업에서 이어간다."""
    from types import SimpleNamespace

    from app.services.classification import pending_items
    from app.services.ingest import ingest
    from collectors.base import CommentRaw, FetchResult, PostRaw
    from tests.conftest import make_target

    user = await make_user(session)
    target, src = await make_target(session, user.id)
    raws = [CommentRaw(external_id=str(i), body=f"글 {i}") for i in range(120)]
    post = PostRaw(external_id=VID, url=f"https://www.youtube.com/watch?v={VID}", title="t")
    st = await ingest(session, src, FetchResult(post=post, comments=raws), target.id)
    await session.commit()

    clock = iter([0, 0, 200, 9999, 9999, 9999])
    monkeypatch.setattr(classify_job, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(classify_job.factory, "build_chain", lambda cfg, s: KeywordClassifier())
    monkeypatch.setattr(classify_job.factory, "build_parallel", lambda cfg: [])
    monkeypatch.setattr(classify_job.factory, "build_reverify", lambda cfg: None)
    assert (await classify_job._classify(st.post_id))["ok"] == 100
    assert len(await pending_items(session, st.post_id)) == 20
