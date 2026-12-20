"""정답 세트 평가 작업: 모델 1개로 라벨 붙은 문장을 모두 판정하고 채점한다."""

from datetime import UTC, datetime
from itertools import groupby

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models import GoldEval, GoldItem
from app.services import budget
from app.services.ai_settings import effective_config
from app.services.gold import score
from classifiers import factory
from classifiers.base import Context, Item
from classifiers.batch import classify_items
from classifiers.chain import BudgetGate, FallbackClassifier
from workers.runtime import log, run_async

_STOPPED = {
    "budget": "오늘 한도를 다 써서 중간에 멈췄습니다.",
    "rate_limited": "모델이 응답하지 않거나 요청이 너무 많아 중간에 멈췄습니다.",
}


async def _evaluate(eval_id: int) -> dict:
    async with AsyncSessionLocal() as session:
        cfg = await effective_config(session)
        ev = await session.get(GoldEval, eval_id)
        if ev is None or ev.status not in ("queued", "running"):
            return {"skipped": "status"}
        ev.status = "running"
        await session.commit()
        try:
            gold = (
                await session.execute(
                    select(GoldItem)
                    .where(GoldItem.owner_id == ev.owner_id, GoldItem.labeled_at.is_not(None))
                    .order_by(GoldItem.platform, GoldItem.context, GoldItem.id)
                )
            ).scalars().all()  # fmt: skip
            # 실제 분류와 같은 조건이 되도록 원글 맥락이 같은 것끼리 묶어 보낸다
            groups = [
                (Context(platform=k[0], text=k[1]), [Item((g.id, 1), g.body) for g in rows])
                for k, rows in groupby(gold, key=lambda g: (g.platform, g.context))
            ]
            labels = {str(g.id): g.label for g in gold}
            # 평가하는 모델만 쓴다 (다른 모델로 넘어가면 점수가 섞인다)
            clf = FallbackClassifier(
                [factory.build(ev.model, cfg)], BudgetGate(cfg, budget.DbCounters(session))
            )
            preds: dict = {}
            stopped = None
            for ctx, items in groups:
                run = await classify_items(clf, items, ctx, cfg.classifier.batch_size)
                preds |= {
                    str(o.key[0]): o.result.model_dump(mode="json")
                    for o in run.outcomes
                    if o.result is not None
                }
                if stopped := run.stopped:
                    break
            ev.predictions, ev.total = preds, len(labels)
            ev.metrics = score(labels, preds) if preds else None
            ev.status = ("partial" if preds else "failed") if stopped else "done"
            ev.error = _STOPPED.get(stopped) if stopped else None
        except Exception as e:
            await session.rollback()
            ev = await session.get(GoldEval, eval_id)
            ev.status, ev.error = "failed", f"평가 중 오류가 났습니다 ({type(e).__name__})."
            log.warning("evaluate.error", eval_id=eval_id, error=type(e).__name__)
        ev.finished_at = datetime.now(UTC)
        await session.commit()
        log.info("evaluate.done", eval_id=eval_id, model=ev.model, status=ev.status)
        return {"status": ev.status}


def run_eval(eval_id: int) -> dict:
    return run_async(lambda: _evaluate(eval_id))
