"""db 모드 화면 확인용 데모 데이터 (실제 API 키 없이 대시보드를 볼 때).

    uv run python -m scripts.seed_demo

데모 계정: demo / demo-password-1  (로컬 확인용. 운영 DB 에서 실행하지 말 것)
모든 본문에는 "[데모]" 가 붙는다. 지우려면 --reset 으로 데모 계정 데이터를 지운다.
"""

import asyncio
import random
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.security import hash_password
from app.db.engine import engine
from app.db.session import AsyncSessionLocal
from app.models import User, WatchTarget
from app.services.classification import pending_items, save_outcomes
from app.services.ingest import get_or_create_source, ingest
from classifiers.base import Result, Usage
from classifiers.batch import Outcome
from collectors.base import CommentRaw, FetchResult, PostRaw

USERNAME, PASSWORD = "demo", "demo-password-1"
VIDEO = "dQw4w9WgXcQ"
POS = ["기쁨", "응원", "칭찬", "감사", "공감"]
NEG = ["분노", "실망", "불신", "조롱", "혐오", "불만"]


async def reset(session) -> None:
    """데모 계정과 그 감시 대상·게시글·댓글·판정을 지운다."""
    user = (
        await session.execute(select(User).where(User.username == USERNAME))
    ).scalar_one_or_none()
    if user is None:
        return
    params = {"uid": user.id}
    comments = (
        "SELECT c.id FROM comments c JOIN posts p ON p.id = c.post_id "
        "JOIN watch_targets t ON t.id = p.target_id WHERE t.owner_id = :uid"
    )
    # 법적 검토 후보·증거 파일·감사 로그 (데모 계정 것만).
    # 잠금 저장소 파일은 governance 우회로 지운다
    cands = "SELECT id FROM legal_candidates WHERE owner_id = :uid"
    paths = (
        (
            await session.execute(
                text(
                    f"SELECT storage_path FROM evidence_files WHERE legal_candidate_id IN ({cands})"
                ),
                params,
            )
        )
        .scalars()
        .all()
    )
    _delete_locked_objects(paths)
    await session.execute(
        text(
            "DELETE FROM audit_log WHERE user_id = :uid OR target IN ("
            f"SELECT 'candidate:' || id FROM legal_candidates WHERE owner_id = :uid UNION "
            "SELECT 'evidence_file:' || id FROM evidence_files "
            f"WHERE legal_candidate_id IN ({cands}))"
        ),
        params,
    )
    await session.execute(
        text(f"DELETE FROM evidence_files WHERE legal_candidate_id IN ({cands})"), params
    )
    await session.execute(text("DELETE FROM legal_candidates WHERE owner_id = :uid"), params)
    for table in (
        "classification_final",
        "classification_runs",
        "review_queue",
        "comment_versions",
        "comment_authors_raw",
    ):
        await session.execute(text(f"DELETE FROM {table} WHERE comment_id IN ({comments})"), params)
    await session.execute(text(f"DELETE FROM comments WHERE id IN ({comments})"), params)
    owned = "SELECT id FROM watch_targets WHERE owner_id = :uid"
    await session.execute(text(f"DELETE FROM posts WHERE target_id IN ({owned})"), params)
    await session.execute(text(f"DELETE FROM analysis_runs WHERE target_id IN ({owned})"), params)
    await session.execute(text("DELETE FROM watch_targets WHERE owner_id = :uid"), params)
    for table in ("gold_evals", "gold_items", "site_profiles"):
        await session.execute(text(f"DELETE FROM {table} WHERE owner_id = :uid"), params)
    await session.execute(text("DELETE FROM users WHERE id = :uid"), params)
    await session.commit()


async def seed() -> None:
    rnd = random.Random(42)
    async with AsyncSessionLocal() as session:
        await reset(session)
        if "--reset" in sys.argv:
            print("데모 데이터를 지웠습니다.")
            return
        user = User(username=USERNAME, password_hash=hash_password(PASSWORD), role="viewer")
        session.add(user)
        await session.flush()
        src = await get_or_create_source(session, "youtube", "youtube")
        url = f"https://www.youtube.com/watch?v={VIDEO}"
        target = WatchTarget(
            owner_id=user.id, created_by=user.id, source_id=src.id, url=url, normalized_url=url
        )
        session.add(target)
        await session.flush()
        target.last_polled_at = datetime.now(UTC)

        now = datetime.now(UTC)
        plan = []
        for i in range(150):
            x = rnd.random()
            pol = "부정" if x < 0.42 else "중립" if x < 0.62 else "긍정"
            flag = (
                ("모욕" if rnd.random() < 0.7 else "협박")
                if pol == "부정" and rnd.random() < 0.07
                else None
            )
            plan.append((f"c{i}", pol, flag, now - timedelta(hours=rnd.randint(0, 24 * 7))))
        result = FetchResult(
            post=PostRaw(
                external_id=VIDEO, url=url, title="[데모] 유튜브 영상", description="데모 데이터"
            ),
            comments=[
                CommentRaw(
                    external_id=cid,
                    body=f"[데모] {'심한 표현 예시' if flag else '댓글'} {cid}",
                    author_display=f"데모닉{cid}",
                    author_platform_id=f"UCdemo{cid}",
                    posted_at=at,
                )
                for cid, _, flag, at in plan
            ],
        )
        stats = await ingest(session, src, result, target.id)
        keys = {i.text: i.key for i in await pending_items(session, stats.post_id)}
        bid = uuid.uuid4()
        outcomes = []
        for cid, pol, flag, _ in plan:
            emo = [] if pol == "중립" else [rnd.choice(NEG if pol == "부정" else POS)]
            r = Result(
                idx=0,
                polarity=pol,
                emotions=emo,
                intensity=3 if flag else rnd.randint(1, 2),
                legal_flag=flag,
                legal_reason="데모 사유" if flag else None,
                confidence=0.85,
            )
            body = f"[데모] {'심한 표현 예시' if flag else '댓글'} {cid}"
            outcomes.append(Outcome(keys[body], "ok", r, bid, Usage()))
        await save_outcomes(session, outcomes, "demo", "demo-model", "v3")
        await session.commit()
    await engine.dispose()
    print(f"데모 데이터를 넣었습니다. 계정 {USERNAME} / {PASSWORD}")


def _delete_locked_objects(paths: list[str]) -> None:
    """데모 증거 파일 삭제. 운영 데이터에는 쓰지 않는다 (잠금을 우회한다)."""
    from app.services.evidence.store import FilesystemStore, S3Store

    s3 = [p for p in paths if p.startswith("s3://")]
    if s3:
        store = S3Store()
        for p in s3:
            key = store._key(p)
            versions = store.client.list_object_versions(Bucket=store.bucket, Prefix=key)
            for v in versions.get("Versions", []) + versions.get("DeleteMarkers", []):
                store.client.delete_object(
                    Bucket=store.bucket, Key=v["Key"], VersionId=v["VersionId"],
                    BypassGovernanceRetention=True,
                )  # fmt: skip
    fs = FilesystemStore()
    for p in paths:
        if p.startswith("file://"):
            f = fs._file(p)
            f.chmod(0o644)
            f.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(seed())
