"""분류 대상 선정과 결과 저장 (single 모드, 설계서 7.3 / 8.3)."""

from sqlalchemy import and_, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClassificationFinal,
    ClassificationRun,
    Comment,
    CommentVersion,
    Post,
    ReviewQueue,
    Source,
)
from classifiers.base import Context, Item
from classifiers.batch import Outcome

LOW_CONFIDENCE = 0.6


async def pending_items(session: AsyncSession, post_id: int, limit: int = 500) -> list[Item]:
    """현재 버전에 최종 판정이 없는 댓글 (삭제됐거나 본문이 지워진 것은 제외)."""
    final_exists = exists().where(
        and_(
            ClassificationFinal.comment_id == Comment.id,
            ClassificationFinal.version == Comment.current_version,
        )
    )
    rows = await session.execute(
        select(Comment.id, Comment.current_version, CommentVersion.body)
        .join(
            CommentVersion,
            and_(
                CommentVersion.comment_id == Comment.id,
                CommentVersion.version == Comment.current_version,
            ),
        )
        .where(
            Comment.post_id == post_id,
            Comment.deleted_at.is_(None),
            CommentVersion.body.is_not(None),
            ~final_exists,
        )
        .order_by(Comment.id)
        .limit(limit)
    )
    return [Item(key=(cid, ver), text=body) for cid, ver, body in rows if body.strip()]


async def post_context(session: AsyncSession, post_id: int) -> Context:
    row = (
        await session.execute(
            select(Source.platform, Post.context)
            .join(Source, Source.id == Post.source_id)
            .where(Post.id == post_id)
        )
    ).one()
    return Context(platform=row.platform, text=row.context or "")


def add_run(
    session: AsyncSession,
    o: Outcome,
    provider: str,
    model: str,
    prompt_version: str,
    mode: str,
    seen: set,
) -> None:
    """판정 이력 1행. 토큰·지연 시간은 배치 단위 값이므로 같은 batch_id 의 첫 행에만 기록한다."""
    first = o.batch_id not in seen
    seen.add(o.batch_id)
    session.add(
        ClassificationRun(
            comment_id=o.key[0],
            version=o.key[1],
            provider=o.usage.provider or provider,
            model=o.usage.model or model,
            model_version=o.usage.model_version,
            prompt_version=prompt_version,
            mode=mode,
            batch_id=o.batch_id,
            status=o.status,
            result=o.result.model_dump(mode="json") if o.result else None,
            error=o.error,
            input_tokens=o.usage.input_tokens if first else None,
            output_tokens=o.usage.output_tokens if first else None,
            cost_usd=o.usage.cost_usd if first else None,
            latency_ms=o.usage.latency_ms if first else None,
        )
    )


async def save_outcomes(
    session: AsyncSession,
    outcomes: list[Outcome],
    provider: str,
    model: str,
    prompt_version: str,
    mode: str = "single",
) -> dict[str, int]:
    counts = {"ok": 0, "blocked": 0, "error": 0, "review": 0}
    usage_recorded: set = set()
    for o in outcomes:
        cid, ver = o.key
        add_run(session, o, provider, model, prompt_version, mode, usage_recorded)
        counts[o.status] += 1
        if o.status != "ok" or o.result is None:
            continue
        r = o.result
        await session.execute(
            insert(ClassificationFinal)
            .values(
                comment_id=cid,
                version=ver,
                polarity=r.polarity,
                primary_emotion=r.primary,
                emotions=list(r.emotions),
                intensity=r.intensity,
                legal_flag=r.legal_flag,
                confidence=r.confidence,
                agreement=None,
                method="single",
            )
            .on_conflict_do_nothing(index_elements=["comment_id", "version"])
        )
        # 먼저 사람 검토 큐에 넣어 두고, 다른 모델과 합의되면 services/consensus.py 가 닫는다
        reason = (
            "legal" if r.legal_flag else ("low_conf" if r.confidence < LOW_CONFIDENCE else None)
        )
        if reason:
            session.add(ReviewQueue(comment_id=cid, version=ver, reason=reason))
            counts["review"] += 1
    await session.flush()
    return counts
