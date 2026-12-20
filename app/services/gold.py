"""정답 세트(골드셋) 만들기와 채점 (설계서 15장)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.hashing import body_hash
from app.core.masking import mask_text
from app.models import GoldEval, GoldItem
from app.schemas.review import Label
from classifiers import factory
from classifiers.base import ClassifierError
from classifiers.chain import PAID_PROVIDERS
from classifiers.config import ClassifierConfig, split_model_ref

POLARITIES = ("긍정", "중립", "부정")


class GoldError(AppError):
    status_code = 422
    code = "GOLD_ERROR"


def configured_models(cfg: ClassifierConfig) -> list[str]:
    """설정 파일에 적힌 모델 중 키가 있어 지금 부를 수 있는 것."""
    c = cfg.classifier
    refs = [c.single.model, *c.fallback_chain, *c.parallel.models, c.legal_reverify,
            *cfg.optional_models]  # fmt: skip
    out = []
    for ref in dict.fromkeys(r for r in refs if r):
        try:
            factory.build(ref, cfg)
        except ClassifierError:
            continue
        out.append(ref)
    return out


def is_paid(ref: str) -> bool:
    return split_model_ref(ref)[0] in PAID_PROVIDERS


async def sample(session: AsyncSession, uid: int, count: int) -> int:
    """내 댓글에서 고르게 뽑는다: 법적 플래그·낮은 신뢰도를 앞에 섞고 나머지는 극성별로.

    무작위로만 뽑으면 드문 법적 플래그가 거의 없어 재현율을 잴 수 없다.
    """
    rows = (
        await session.execute(
            text("""
            WITH mine AS (
                SELECT v.body, s.platform, coalesce(p.context, '') AS context,
                       CASE WHEN f.legal_flag IS NOT NULL THEN 'legal'
                            WHEN f.confidence < 0.6 THEN 'low'
                            ELSE f.polarity END AS grp
                FROM comments c
                JOIN comment_versions v ON v.comment_id = c.id AND v.version = c.current_version
                JOIN classification_final f ON f.comment_id = c.id AND f.version = v.version
                JOIN posts p ON p.id = c.post_id
                JOIN watch_targets t ON t.id = p.target_id
                JOIN sources s ON s.id = p.source_id
                WHERE t.owner_id = :uid AND c.deleted_at IS NULL AND length(v.body) > 1
                  AND NOT EXISTS (
                      SELECT 1 FROM gold_items g WHERE g.owner_id = :uid AND g.body_hash = v.body_hash)
            ), ranked AS (
                SELECT *, row_number() OVER (PARTITION BY grp ORDER BY random()) AS rn FROM mine
            )
            SELECT body, platform, context FROM ranked ORDER BY rn, random() LIMIT :n
            """),  # noqa: E501
            {"uid": uid, "n": count},
        )
    ).all()
    added = 0
    for r in rows:
        res = await session.execute(
            insert(GoldItem)
            .values(
                owner_id=uid, platform=r.platform, context=mask_text(r.context),
                body=mask_text(r.body), body_hash=body_hash(r.body),
            )
            .on_conflict_do_nothing(index_elements=["owner_id", "body_hash"])
            .returning(GoldItem.id)
        )  # fmt: skip
        added += res.scalar_one_or_none() is not None
    await session.commit()
    return added


async def next_item(session: AsyncSession, uid: int) -> GoldItem | None:
    return (
        await session.execute(
            select(GoldItem)
            .where(GoldItem.owner_id == uid, GoldItem.labeled_at.is_(None))
            .order_by(GoldItem.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def counts(session: AsyncSession, uid: int) -> tuple[int, int]:
    """(전체, 라벨 붙인 수)"""
    row = (
        await session.execute(
            select(func.count(), func.count(GoldItem.labeled_at)).where(GoldItem.owner_id == uid)
        )
    ).one()
    return row[0], row[1]


async def _own(session: AsyncSession, uid: int, item_id: int) -> GoldItem:
    g = await session.get(GoldItem, item_id)
    if g is None or g.owner_id != uid:
        raise NotFoundError("정답 세트 항목을 찾을 수 없습니다.")
    return g


async def label(session: AsyncSession, uid: int, item_id: int, value: Label) -> None:
    g = await _own(session, uid, item_id)
    g.label, g.labeled_at = value.model_dump(), datetime.now(UTC)
    await session.commit()


async def remove(session: AsyncSession, uid: int, item_id: int) -> None:
    """판단하기 어렵거나 쓸모없는 문장을 세트에서 뺀다."""
    await session.delete(await _own(session, uid, item_id))
    await session.commit()


async def start_eval(session: AsyncSession, uid: int, model: str, cfg: ClassifierConfig) -> int:
    if model not in configured_models(cfg):
        raise GoldError("설정 파일에 없거나 API 키가 없는 모델입니다.")
    _, labeled = await counts(session, uid)
    if not labeled:
        raise GoldError("정답을 붙인 문장이 없습니다. 먼저 정답을 붙여 주세요.")
    busy = (
        await session.execute(
            select(func.count()).where(
                GoldEval.owner_id == uid, GoldEval.status.in_(("queued", "running"))
            )
        )
    ).scalar_one()
    if busy:
        raise ConflictError("이미 진행 중인 평가가 있습니다.")
    ev = GoldEval(owner_id=uid, model=model, prompt_version=cfg.prompt_version, total=labeled)
    session.add(ev)
    await session.commit()
    return ev.id


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def score(labels: dict[str, dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """정답과 모델 판정을 비교한다. 답하지 못한 문장은 점수에서 빼고 answered 로 알린다."""
    pairs = [(labels[k], preds[k]) for k in labels if k in preds]
    confusion = {g: dict.fromkeys(POLARITIES, 0) for g in POLARITIES}
    for g, p in pairs:
        confusion[g["polarity"]][p["polarity"]] += 1
    right = sum(confusion[x][x] for x in POLARITIES)
    emo = [(g, p) for g, p in pairs if g["polarity"] != "중립" and g.get("primary")]
    flagged = [(g, p) for g, p in pairs if g.get("legal_flag")]
    called = [(g, p) for g, p in pairs if p.get("legal_flag")]
    hit = sum(1 for _, p in flagged if p.get("legal_flag"))
    return {
        "answered": len(pairs),
        "polarity_accuracy": _ratio(right, len(pairs)),
        "confusion": confusion,  # 정답 → 모델 판정
        "recall": {x: _ratio(confusion[x][x], sum(confusion[x].values())) for x in POLARITIES},
        "primary_accuracy": _ratio(sum(g["primary"] == p.get("primary") for g, p in emo), len(emo)),
        "intensity_close": _ratio(
            sum(abs(g["intensity"] - p["intensity"]) <= 1 for g, p in pairs), len(pairs)
        ),
        # 법적 플래그: 종류가 달라도 '붙였는지'로 센다 (사람이 다시 보므로 놓치지 않는 것이 중요)
        "legal_total": len(flagged),
        "legal_recall": _ratio(hit, len(flagged)),
        "legal_precision": _ratio(hit, len(called)),
    }
