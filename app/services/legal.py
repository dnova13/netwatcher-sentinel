"""법적 검토 대상 처리 (설계서 7.3, 9.1).

1. 법적 재검증: single 판정에 법적 플래그가 붙은 건을 재검증 모델(유료 권장)로 다시 판정한다.
   재검증 결과가 최종 판정의 legal_flag 를 덮어쓴다. 모델이 없거나 실패하면 원래 판정을 유지하고
   사람 검토 큐(이미 들어가 있음)에 맡긴다.
2. 후보 생성: 최종 판정에 법적 플래그가 있는 댓글을 legal_candidates 로 복사한다.
   작성자 원본 표기(30일 보관 테이블)와 본문 스냅샷을 여기서 영구 보관 쪽으로 옮긴다.
"""

import hashlib
from datetime import UTC, datetime

from sqlalchemy import and_, exists, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClassificationFinal,
    ClassificationRun,
    Comment,
    CommentAuthorRaw,
    CommentVersion,
    LegalCandidate,
    Post,
    ReviewQueue,
    Source,
    WatchTarget,
)
from classifiers.base import Classifier, Context, Item
from classifiers.batch import classify_items

REVERIFY = "reverify"


def _flagged_in_post(post_id: int):
    return (
        select(Comment.id, Comment.current_version, CommentVersion.body)
        .join(
            ClassificationFinal,
            and_(
                ClassificationFinal.comment_id == Comment.id,
                ClassificationFinal.version == Comment.current_version,
            ),
        )
        .join(
            CommentVersion,
            and_(
                CommentVersion.comment_id == Comment.id,
                CommentVersion.version == Comment.current_version,
            ),
        )
        .where(
            Comment.post_id == post_id,
            ClassificationFinal.legal_flag.is_not(None),
            CommentVersion.body.is_not(None),
        )
    )


async def reverify_flagged(
    session: AsyncSession,
    post_id: int,
    classifier: Classifier,
    context: Context,
    prompt_version: str,
    batch_size: int = 10,
) -> dict[str, int]:
    """아직 재검증하지 않은 법적 플래그 건을 다시 판정한다. 결과 건수를 돌려준다."""
    already = exists().where(
        and_(
            ClassificationRun.comment_id == Comment.id,
            ClassificationRun.version == Comment.current_version,
            ClassificationRun.mode == REVERIFY,
            ClassificationRun.status == "ok",
        )
    )
    rows = (await session.execute(_flagged_in_post(post_id).where(~already))).all()
    counts = {"kept": 0, "cleared": 0, "changed": 0, "failed": 0}
    if not rows:
        return counts
    items = [Item(key=(cid, ver), text=body) for cid, ver, body in rows]
    run = await classify_items(classifier, items, context, batch_size)
    done = {o.key for o in run.outcomes}
    for o in run.outcomes:
        cid, ver = o.key
        session.add(
            ClassificationRun(
                comment_id=cid,
                version=ver,
                provider=o.usage.provider or classifier.provider,
                model=o.usage.model or classifier.model,
                model_version=o.usage.model_version,
                prompt_version=prompt_version,
                mode=REVERIFY,
                batch_id=o.batch_id,
                status=o.status,
                result=o.result.model_dump(mode="json") if o.result else None,
                error=o.error,
                input_tokens=o.usage.input_tokens,
                output_tokens=o.usage.output_tokens,
                cost_usd=o.usage.cost_usd,
                latency_ms=o.usage.latency_ms,
            )
        )
        if o.status != "ok" or o.result is None:
            counts["failed"] += 1
            continue
        final = await session.get(ClassificationFinal, (cid, ver))
        old = final.legal_flag
        new = o.result.legal_flag
        final.legal_flag = new
        if new is None:
            counts["cleared"] += 1
            # 재검증에서 플래그가 빠지면 '법적' 검토 항목은 닫는다 (사람이 다시 열 수 있음)
            await session.execute(
                update(ReviewQueue)
                .where(
                    ReviewQueue.comment_id == cid,
                    ReviewQueue.version == ver,
                    ReviewQueue.reason == "legal",
                    ReviewQueue.status == "open",
                )
                .values(status="auto_cleared")
            )
        elif new != old:
            counts["changed"] += 1
        else:
            counts["kept"] += 1
    counts["failed"] += len(items) - len(done)  # 예산·한도로 손대지 못한 건
    await session.flush()
    return counts


async def _reason_and_model(session: AsyncSession, cid: int, ver: int) -> tuple[str | None, str]:
    """사유는 재검증 결과를 우선한다."""
    rows = (
        await session.execute(
            select(ClassificationRun.mode, ClassificationRun.provider, ClassificationRun.model,
                   ClassificationRun.result)
            .where(
                ClassificationRun.comment_id == cid,
                ClassificationRun.version == ver,
                ClassificationRun.status == "ok",
            )
            .order_by(ClassificationRun.id.desc())
        )
    ).all()  # fmt: skip
    rows.sort(key=lambda r: r.mode != REVERIFY)  # 재검증이 앞으로 (안정 정렬)
    for r in rows:
        if r.result and r.result.get("legal_flag"):
            return r.result.get("legal_reason"), f"{r.provider}:{r.model}"
    return None, f"{rows[0].provider}:{rows[0].model}" if rows else "unknown"


async def create_candidates(session: AsyncSession, post_id: int) -> list[int]:
    """법적 플래그가 있는데 후보가 없는 댓글을 후보로 만든다. 새로 만든 후보 id 목록."""
    has_candidate = exists().where(
        and_(
            LegalCandidate.comment_id == Comment.id,
            LegalCandidate.version == Comment.current_version,
        )
    )
    flagged = (
        await session.execute(
            select(
                Comment, CommentVersion.body, ClassificationFinal.legal_flag,
                Post.url.label("post_url"), Post.title, WatchTarget.owner_id,
                WatchTarget.id.label("target_id"), Source.platform,
                CommentAuthorRaw.author_display, CommentAuthorRaw.author_platform_id,
            )
            .join(ClassificationFinal, and_(
                ClassificationFinal.comment_id == Comment.id,
                ClassificationFinal.version == Comment.current_version))
            .join(CommentVersion, and_(
                CommentVersion.comment_id == Comment.id,
                CommentVersion.version == Comment.current_version))
            .join(Post, Post.id == Comment.post_id)
            .join(WatchTarget, WatchTarget.id == Post.target_id)
            .join(Source, Source.id == Post.source_id)
            .outerjoin(CommentAuthorRaw, CommentAuthorRaw.comment_id == Comment.id)
            .where(
                Comment.post_id == post_id,
                ClassificationFinal.legal_flag.is_not(None),
                CommentVersion.body.is_not(None),
                ~has_candidate,
            )
        )
    ).all()  # fmt: skip
    created: list[int] = []
    for row in flagged:
        c: Comment = row.Comment
        reason, judged_by = await _reason_and_model(session, c.id, c.current_version)
        new_id = (
            await session.execute(
                insert(LegalCandidate)
                .values(
                    owner_id=row.owner_id,
                    target_id=row.target_id,
                    comment_id=c.id,
                    version=c.current_version,
                    kind=c.kind,
                    platform=row.platform,
                    post_title=row.title,
                    posted_at=c.posted_at,
                    collected_at=c.first_seen_at or datetime.now(UTC),
                    judged_by=judged_by,
                    flag=row.legal_flag,
                    reason=reason,
                    body_snapshot=row.body,
                    body_hash=hashlib.sha256(row.body.encode("utf-8")).hexdigest(),
                    author_display=row.author_display,
                    author_platform_id=row.author_platform_id,
                    post_url=row.post_url,
                    comment_url=c.url or comment_url(row.platform, row.post_url, c.external_id),
                )
                .on_conflict_do_nothing(index_elements=["comment_id", "version"])
                .returning(LegalCandidate.id)
            )
        ).scalar_one_or_none()
        if new_id is not None:
            created.append(new_id)
    await session.flush()
    return created


def comment_url(platform: str, post_url: str | None, external_id: str) -> str | None:
    """댓글로 바로 가는 주소. YouTube 는 &lc= 를 붙이면 그 댓글이 맨 위에 나온다."""
    if not post_url:
        return None
    if platform == "youtube":
        return f"{post_url}{'&' if '?' in post_url else '?'}lc={external_id}"
    return post_url
