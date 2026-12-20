"""사람 검토 큐 (설계서 8장): 모델끼리 갈렸거나 확신이 낮은 판정을 사람이 정한다."""

from datetime import UTC, datetime

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.models import AuditLog, ClassificationFinal, ReviewQueue
from app.schemas.review import Label, ReviewItem, ReviewPage, Vote
from app.services.legal import create_candidates

_OWNED = """
    FROM review_queue q
    JOIN comments c ON c.id = q.comment_id AND c.current_version = q.version
    JOIN comment_versions v ON v.comment_id = q.comment_id AND v.version = q.version
    JOIN posts p ON p.id = c.post_id
    JOIN watch_targets t ON t.id = p.target_id
    JOIN sources s ON s.id = p.source_id
    JOIN classification_final f ON f.comment_id = q.comment_id AND f.version = q.version
    WHERE t.owner_id = :uid AND q.status = 'open' AND v.body IS NOT NULL
"""


async def list_open(session: AsyncSession, uid: int, limit: int) -> ReviewPage:
    total = (
        await session.execute(
            text(f"SELECT count(DISTINCT (q.comment_id, q.version)) {_OWNED}"), {"uid": uid}
        )
    ).scalar_one()
    rows = (
        await session.execute(
            text(f"""
            SELECT DISTINCT ON (q.comment_id) q.id, q.reason, q.comment_id, q.version, q.created_at,
                   v.body, c.url, p.url AS post_url, p.title AS post_title, s.platform,
                   f.polarity, f.primary_emotion, f.emotions, f.intensity, f.legal_flag
            {_OWNED} ORDER BY q.comment_id DESC, q.id LIMIT :limit
            """),
            {"uid": uid, "limit": limit},
        )
    ).all()
    votes: dict[int, list[Vote]] = {}
    if rows:
        runs = await session.execute(
            text("""
            SELECT r.comment_id, r.version, r.provider, r.model, r.mode, r.status, r.result
            FROM classification_runs r WHERE r.comment_id = ANY(:ids) ORDER BY r.id
            """),
            {"ids": [r.comment_id for r in rows]},
        )
        version = {r.comment_id: r.version for r in rows}
        for r in runs:
            if r.version != version[r.comment_id]:
                continue
            res = r.result or {}
            votes.setdefault(r.comment_id, []).append(
                Vote(
                    model=f"{r.provider}:{r.model}", mode=r.mode, status=r.status,
                    polarity=res.get("polarity"), primary=res.get("primary"),
                    intensity=res.get("intensity"), legal_flag=res.get("legal_flag"),
                    legal_reason=res.get("legal_reason"), confidence=res.get("confidence"),
                )
            )  # fmt: skip
    return ReviewPage(
        total=total,
        items=[
            ReviewItem(
                id=r.id, reason=r.reason, body=r.body, platform=r.platform,
                url=r.url or r.post_url, post_title=r.post_title, created_at=r.created_at,
                current=Label(
                    polarity=r.polarity, primary=r.primary_emotion, emotions=list(r.emotions),
                    intensity=r.intensity, legal_flag=r.legal_flag,
                ),
                votes=votes.get(r.comment_id, []),
            )
            for r in rows
        ],
    )  # fmt: skip


async def resolve(session: AsyncSession, uid: int, review_id: int, label: Label) -> list[int]:
    """사람의 판정으로 확정한다. 새로 생긴 법적 검토 항목 id 를 돌려준다."""
    row = (
        await session.execute(
            text("""
            SELECT q.comment_id, q.version, q.status, c.post_id FROM review_queue q
            JOIN comments c ON c.id = q.comment_id
            JOIN posts p ON p.id = c.post_id
            JOIN watch_targets t ON t.id = p.target_id
            WHERE q.id = :id AND t.owner_id = :uid
            """),
            {"id": review_id, "uid": uid},
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("검토 항목을 찾을 수 없습니다.")
    if row.status != "open":
        raise ConflictError("이미 처리된 검토 항목입니다.")
    f = (
        await session.execute(
            select(ClassificationFinal).where(
                ClassificationFinal.comment_id == row.comment_id,
                ClassificationFinal.version == row.version,
            )
        )
    ).scalar_one()
    before = {"polarity": f.polarity, "primary": f.primary_emotion, "legal_flag": f.legal_flag}
    f.polarity, f.primary_emotion, f.emotions = label.polarity, label.primary, label.emotions
    f.intensity, f.legal_flag = label.intensity, label.legal_flag
    f.confidence, f.method, f.decided_at = None, "human", datetime.now(UTC)
    await session.execute(
        update(ReviewQueue)
        .where(
            ReviewQueue.comment_id == row.comment_id,
            ReviewQueue.version == row.version,
            ReviewQueue.status == "open",
        )
        .values(status="resolved", resolved_by=uid, resolved_at=datetime.now(UTC))
    )
    session.add(
        AuditLog(user_id=uid, action="review.resolve", target=f"comment:{row.comment_id}",
                 detail={"before": before, "after": label.model_dump()})
    )  # fmt: skip
    await session.flush()
    created = await create_candidates(session, row.post_id)
    await session.commit()
    return created
