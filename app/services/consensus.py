"""애매한 건만 다른 모델로 다시 판정해 합의를 낸다 (설계서 7.3, 8장).

기본 모델의 판정은 이미 있으므로 그대로 한 표로 쓰고, 나머지 모델만 부른다.
"""

from sqlalchemy import and_, exists, or_, select, update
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
from app.services.classification import add_run
from classifiers.base import Classifier, Context, Item, Result
from classifiers.batch import classify_items
from classifiers.chain import BudgetGate, FallbackClassifier
from classifiers.config import ClassifierConfig
from consensus.engine import decide

PARALLEL = "parallel"
# 한 번에 물어볼 건수. 무료 모델이 느려서 작게 나누고, 작업이 시간을 확인하며 반복한다
MAX_PER_JOB = 50


async def mode_for(session: AsyncSession, post_id: int, cfg: ClassifierConfig) -> str:
    """전역 기본값 < 설정 파일의 출처별 값 < sources.mode_override"""
    row = (
        await session.execute(
            select(Source.platform, Source.mode_override)
            .join(Post, Post.source_id == Source.id)
            .where(Post.id == post_id)
        )
    ).one()
    by_file = cfg.classifier.overrides.get(row.platform)
    return row.mode_override or by_file or cfg.classifier.mode


async def promoted_items(
    session: AsyncSession, post_id: int, cfg: ClassifierConfig, everything: bool
) -> list[Item]:
    """다른 모델에도 물어볼 건: 신뢰도가 낮거나 법적 플래그가 붙은 단독 판정."""
    tried = exists().where(
        and_(
            ClassificationRun.comment_id == Comment.id,
            ClassificationRun.version == Comment.current_version,
            ClassificationRun.mode == PARALLEL,
        )
    )
    conds = [ClassificationFinal.confidence < cfg.classifier.promote.confidence_below]
    if cfg.classifier.promote.on_legal_flag:
        conds.append(ClassificationFinal.legal_flag.is_not(None))
    q = (
        select(Comment.id, Comment.current_version, CommentVersion.body)
        .join(ClassificationFinal, and_(
            ClassificationFinal.comment_id == Comment.id,
            ClassificationFinal.version == Comment.current_version))
        .join(CommentVersion, and_(
            CommentVersion.comment_id == Comment.id,
            CommentVersion.version == Comment.current_version))
        .where(
            Comment.post_id == post_id,
            Comment.deleted_at.is_(None),
            CommentVersion.body.is_not(None),
            ClassificationFinal.method == "single",  # 사람이 정한 판정은 건드리지 않는다
            ~tried,
        )
        .order_by(Comment.id)
        .limit(MAX_PER_JOB)
    )  # fmt: skip
    if not everything:
        q = q.where(or_(*conds))
    return [Item(key=(cid, ver), text=body) for cid, ver, body in await session.execute(q)]


async def set_review(session: AsyncSession, cid: int, ver: int, reason: str | None) -> None:
    """열린 검토 항목은 댓글마다 하나만 둔다. reason 이 없으면 닫는다."""
    where = (
        ReviewQueue.comment_id == cid, ReviewQueue.version == ver, ReviewQueue.status == "open",
    )  # fmt: skip
    ids = (await session.execute(select(ReviewQueue.id).where(*where))).scalars().all()
    if reason is None or len(ids) > 1:
        await session.execute(update(ReviewQueue).where(*where).values(status="auto_cleared"))
        ids = []
    if reason is None:
        return
    if ids:
        await session.execute(
            update(ReviewQueue).where(ReviewQueue.id == ids[0]).values(reason=reason)
        )
    else:
        session.add(ReviewQueue(comment_id=cid, version=ver, reason=reason))


async def _votes(session: AsyncSession, cid: int, ver: int) -> list[Result]:
    """모델마다 마지막 정상 판정 1표. 먼저 판정한 기본 모델이 맨 앞."""
    rows = await session.execute(
        select(ClassificationRun)
        .where(
            ClassificationRun.comment_id == cid,
            ClassificationRun.version == ver,
            ClassificationRun.mode.in_(("single", PARALLEL)),
            ClassificationRun.status == "ok",
        )
        .order_by(ClassificationRun.id)
    )
    by_model: dict[tuple[str, str], Result] = {}
    for r in rows.scalars():
        by_model[(r.provider, r.model)] = Result.model_validate(r.result)
    return list(by_model.values())


async def run_consensus(
    session: AsyncSession,
    post_id: int,
    cfg: ClassifierConfig,
    models: list[Classifier],
    gate: BudgetGate,
    context: Context,
    everything: bool = False,
) -> dict[str, int]:
    counts = {"full": 0, "soft": 0, "hard": 0, "low_votes": 0}
    items = await promoted_items(session, post_id, cfg, everything)
    if not items or not models:
        return {}
    keys = [i.key for i in items]
    done_by: dict[tuple[int, int], set] = {k: set() for k in keys}
    for r in await session.execute(
        select(ClassificationRun.comment_id, ClassificationRun.version,
               ClassificationRun.provider, ClassificationRun.model)
        .where(ClassificationRun.comment_id.in_([k[0] for k in keys]),
               ClassificationRun.mode == "single", ClassificationRun.status == "ok")
    ):  # fmt: skip
        done_by.get((r.comment_id, r.version), set()).add((r.provider, r.model))

    asked: set[tuple[int, int]] = set()
    for m in models:
        todo = [i for i in items if (m.provider, m.model) not in done_by[i.key]]
        if not todo:
            continue
        # 한도·장애로 멈추면 그 모델의 표 없이 진행한다
        run = await classify_items(
            FallbackClassifier([m], gate), todo, context, cfg.classifier.batch_size
        )
        seen: set = set()
        for o in run.outcomes:
            add_run(session, o, m.provider, m.model, cfg.prompt_version, PARALLEL, seen)
            asked.add(o.key)
        await session.commit()

    for cid, ver in keys:
        if (cid, ver) not in asked:
            continue  # 아무 모델도 답하지 못했으면 그대로 두고 다음에 다시 시도한다
        d = decide(await _votes(session, cid, ver))
        counts[d.agreement or "low_votes"] += 1
        await set_review(session, cid, ver, d.review)
        if d.agreement is None:
            continue
        f = await session.get(ClassificationFinal, (cid, ver))
        f.polarity, f.primary_emotion = d.final.polarity, d.final.primary
        f.emotions, f.intensity = list(d.final.emotions), d.final.intensity
        f.legal_flag, f.confidence = d.final.legal_flag, d.final.confidence
        f.agreement, f.method = d.agreement, d.method
    await session.commit()
    return counts
