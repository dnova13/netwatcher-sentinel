"""DB 가 필요한 테스트: 수집 저장 → 분류 저장 → 조회 API 까지의 흐름."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.models import (
    ClassificationFinal,
    ClassificationRun,
    Comment,
    CommentAuthorRaw,
    CommentVersion,
    ReviewQueue,
)
from app.services import budget
from app.services.classification import pending_items, save_outcomes
from app.services.ingest import ingest
from classifiers.base import Result, Usage
from classifiers.batch import Outcome
from collectors.base import CommentRaw, FetchResult, PostRaw
from tests.conftest import login, make_target, make_user

VID = "dQw4w9WgXcQ"


def _fetch(comments: list[tuple[str, str]], complete: bool = True, limit_reached=False):
    return FetchResult(
        post=PostRaw(
            external_id=VID,
            url=f"https://www.youtube.com/watch?v={VID}",
            title="영상",
            description="설명",
            posted_at=datetime.now(UTC),
        ),
        comments=[
            CommentRaw(
                external_id=cid,
                body=body,
                author_display=f"닉-{cid}",
                author_platform_id=f"UC{cid:0>22}",
            )
            for cid, body in comments
        ],
        complete=complete and not limit_reached,
        limit_reached=limit_reached,
    )


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def _setup(session):
    user = await make_user(session)
    target, src = await make_target(session, user.id)
    return target, src


async def test_ingest_versions_deletion_and_author_separation(session) -> None:
    target, src = await _setup(session)
    tid = target.id

    s1 = await ingest(session, src, _fetch([("a", "좋아요"), ("b", "별로네요")]), tid)
    await session.commit()
    assert (s1.new, s1.changed, s1.deleted) == (2, 0, 0)
    assert len(s1.to_classify) == 2

    # 트랙 A 에는 원본 표기가 없고, 원본은 TTL 테이블에만 있다
    c = (await session.execute(select(Comment).where(Comment.external_id == "a"))).scalar_one()
    assert c.author_key and "닉-a" not in c.author_key and "UC" not in c.author_key
    raw = await session.get(CommentAuthorRaw, c.id)
    assert raw.author_display == "닉-a" and raw.expires_at > datetime.now(UTC)

    # 같은 내용 재수집 → 변화 없음 / 본문 수정 → 버전 2 / 목록에서 사라짐 → 삭제 기록
    s2 = await ingest(session, src, _fetch([("a", "좋아요")]), tid)
    await session.commit()
    assert (s2.new, s2.changed, s2.deleted) == (0, 0, 1)
    s3 = await ingest(session, src, _fetch([("a", "좋아요!! 최고")]), tid)
    await session.commit()
    assert s3.changed == 1 and s3.to_classify == [(c.id, 2)]
    await session.refresh(c)
    assert c.current_version == 2
    assert await _count(session, CommentVersion) == 3  # a v1, a v2, b v1

    # 끝까지 못 읽은 수집은 삭제 감지를 하지 않는다
    s4 = await ingest(session, src, _fetch([], complete=False), tid)
    await session.commit()
    assert s4.deleted == 0
    # 상한(1,000건)에 걸린 수집도 마찬가지
    s5 = await ingest(session, src, _fetch([], limit_reached=True), tid)
    await session.commit()
    assert s5.deleted == 0


async def test_same_video_is_stored_separately_per_user(session) -> None:
    """v3: 사용자별 완전 분리. 같은 영상도 사용자마다 따로 저장한다."""
    a = await make_user(session, "alice")
    b = await make_user(session, "bob")
    ta, src = await make_target(session, a.id)
    tb, _ = await make_target(session, b.id)
    sa = await ingest(session, src, _fetch([("x", "좋아요")]), ta.id)
    sb = await ingest(session, src, _fetch([("x", "좋아요")]), tb.id)
    await session.commit()
    assert sa.post_id != sb.post_id and sa.new == sb.new == 1


async def test_classification_save_and_review_queue(session) -> None:
    target, src = await _setup(session)
    stats = await ingest(
        session, src, _fetch([("a", "좋아요"), ("b", "꺼져"), ("c", "음")]), target.id
    )
    await session.commit()

    items = await pending_items(session, stats.post_id)
    assert len(items) == 3
    keys = {i.text: i.key for i in items}
    bid = uuid.uuid4()
    usage = Usage(input_tokens=100, output_tokens=20, latency_ms=500, model_version="m-1")

    def res(polarity, emo, flag=None, conf=0.9):
        return Result(
            idx=0,
            polarity=polarity,
            emotions=emo,
            primary=emo[0] if emo else None,
            intensity=2,
            legal_flag=flag,
            confidence=conf,
        )

    outcomes = [
        Outcome(keys["좋아요"], "ok", res("긍정", ["기쁨"]), bid, usage),
        Outcome(keys["꺼져"], "ok", res("부정", ["혐오"], flag="모욕"), bid, usage),
        Outcome(keys["음"], "error", None, uuid.uuid4(), Usage(), "응답 형식 오류"),
    ]
    counts = await save_outcomes(session, outcomes, "groq", "openai/gpt-oss-120b", "v2")
    await session.commit()

    assert counts == {"ok": 2, "blocked": 0, "error": 1, "review": 1}
    assert await _count(session, ClassificationRun) == 3
    assert await _count(session, ClassificationFinal) == 2
    rq = (await session.execute(select(ReviewQueue))).scalars().all()
    assert [r.reason for r in rq] == ["legal"]
    # 토큰은 배치의 첫 행에만 기록 (비용 집계 중복 방지)
    tokens = (
        (
            await session.execute(
                select(ClassificationRun.input_tokens).where(ClassificationRun.batch_id == bid)
            )
        )
        .scalars()
        .all()
    )
    assert sorted(t for t in tokens if t) == [100] and tokens.count(None) == 1

    # 실패한 1건만 다시 분류 대상
    assert [i.text for i in await pending_items(session, stats.post_id)] == ["음"]


async def test_budget_try_consume_respects_limit(session) -> None:
    assert await budget.try_consume(session, "groq_calls", limit=2)
    assert await budget.try_consume(session, "groq_calls", limit=2)
    assert not await budget.try_consume(session, "groq_calls", limit=2)
    assert await budget.get(session, "groq_calls") == 2
    await budget.add(session, budget.YOUTUBE_UNITS, 7)
    assert await budget.get(session, budget.YOUTUBE_UNITS) == 7


# ---- API ----------------------------------------------------------------------
def test_targets_api_requires_login_and_is_per_user(client) -> None:
    assert client.get("/api/v1/targets").status_code == 401
    alice = login(client, "alice")
    bob = login(client, "bob")

    res = client.post(
        "/api/v1/targets", json={"url": f"https://youtu.be/{VID}?si=x"}, headers=alice
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["normalized_url"] == f"https://www.youtube.com/watch?v={VID}"
    assert body["adapter"] == "youtube" and body["kind"] == "post"

    url = f"https://www.youtube.com/watch?v={VID}"
    assert client.post("/api/v1/targets", json={"url": url}, headers=alice).status_code == 409
    # 다른 사용자는 같은 링크를 따로 등록할 수 있다
    assert client.post("/api/v1/targets", json={"url": url}, headers=bob).status_code == 201

    bad = client.post("/api/v1/targets", json={"url": "https://gall.dcinside.com/x"}, headers=alice)
    assert bad.status_code == 422 and bad.json()["code"] == "UNSUPPORTED_SITE"

    upd = client.patch(
        f"/api/v1/targets/{body['id']}", json={"active": False, "poll_minutes": 30}, headers=alice
    )
    assert upd.json()["active"] is False and upd.json()["poll_interval"] == "PT30M"
    assert len(client.get("/api/v1/targets", headers=alice).json()) == 1
    # 남의 대상은 없는 것으로 보인다
    assert client.get(f"/api/v1/targets/{body['id']}", headers=bob).status_code == 404
    assert (
        client.patch(
            f"/api/v1/targets/{body['id']}", json={"active": True}, headers=bob
        ).status_code
        == 404
    )


def _seed_for(username: str) -> int:
    """API 테스트용 데이터: username 의 감시 대상에 댓글 3개, 2개 분류(1개는 모욕 플래그)."""
    import asyncio

    from sqlalchemy import select as sa_select

    from app.db.engine import engine
    from app.db.session import AsyncSessionLocal
    from app.models import User

    async def seed():
        # 테스트 클라이언트 루프에서 만든 연결은 닫지 않고 버린다 (다른 루프에서 쓰면 충돌)
        await engine.dispose(close=False)
        async with AsyncSessionLocal() as s:
            user = (await s.execute(sa_select(User).where(User.username == username))).scalar_one()
            target, src = await make_target(s, user.id)
            st = await ingest(
                s, src, _fetch([("a", "좋아요"), ("b", "꺼져라"), ("c", "음")]), target.id
            )
            items = {i.text: i.key for i in await pending_items(s, st.post_id)}
            bid = uuid.uuid4()
            await save_outcomes(
                s,
                [
                    Outcome(
                        items["좋아요"],
                        "ok",
                        Result(
                            idx=0, polarity="긍정", emotions=["기쁨"], intensity=1, confidence=0.9
                        ),
                        bid,
                        Usage(),
                    ),
                    Outcome(
                        items["꺼져라"],
                        "ok",
                        Result(
                            idx=1,
                            polarity="부정",
                            emotions=["혐오"],
                            intensity=3,
                            legal_flag="모욕",
                            legal_reason="경멸 표현",
                            confidence=0.9,
                        ),
                        bid,
                        Usage(),
                    ),
                ],
                "groq",
                "m",
                "v3",
            )
            await s.commit()
            return st.post_id

    post_id = asyncio.run(seed())
    asyncio.run(engine.dispose())
    return post_id


def test_posts_stats_legal_api(client) -> None:
    alice = login(client, "alice")
    bob = login(client, "bob")
    post_id = _seed_for("alice")

    posts = client.get("/api/v1/posts", headers=alice).json()
    assert posts[0]["comment_count"] == 3 and posts[0]["classified_count"] == 2
    assert posts[0]["polarity"] == {"긍정": 1, "부정": 1, "중립": 0}
    assert posts[0]["target_kind"] == "post"

    comments = client.get(f"/api/v1/posts/{post_id}/comments", headers=alice).json()
    assert len(comments) == 3 and {c["kind"] for c in comments} == {"comment"}
    dumped = str(comments)
    assert "닉-" not in dumped and "author" not in dumped  # 일반 조회는 작성자 미노출
    pos = client.get(
        f"/api/v1/posts/{post_id}/comments", params={"polarity": "긍정"}, headers=alice
    ).json()
    assert pos[0]["classification"]["emotions"] == ["기쁨"]

    stats = client.get("/api/v1/stats/sentiment", headers=alice).json()
    assert stats["total"] == 2 and stats["emotions"] == {"기쁨": 1, "혐오": 1}
    assert stats["intensity"] == {"1": 1, "3": 1} and stats["legal_flags"] == {"모욕": 1}
    assert len(stats["daily"]) == 1 and stats["daily"][0]["긍정"] == 1

    # 법적 검토: 작성자 표기와 사유 포함
    flagged = client.get("/api/v1/legal/flagged", headers=alice).json()
    assert len(flagged) == 1
    assert flagged[0]["body"] == "꺼져라" and flagged[0]["author_display"] == "닉-b"
    assert flagged[0]["legal_flag"] == "모욕" and flagged[0]["legal_reason"] == "경멸 표현"
    assert flagged[0]["target_id"] == posts[0]["target_id"]

    # 다른 사용자에게는 아무것도 보이지 않는다
    assert client.get("/api/v1/posts", headers=bob).json() == []
    assert client.get(f"/api/v1/posts/{post_id}/comments", headers=bob).status_code == 404
    assert client.get("/api/v1/stats/sentiment", headers=bob).json()["total"] == 0
    assert client.get("/api/v1/legal/flagged", headers=bob).json() == []
