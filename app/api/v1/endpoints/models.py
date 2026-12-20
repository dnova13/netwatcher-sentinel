"""모델 품질과 정답 세트 평가 (db 모드)."""

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.models import GoldEval
from app.schemas.quality import (
    EvalCreate,
    EvalRead,
    GoldModel,
    GoldNext,
    GoldSample,
    GoldStatus,
    QualityRead,
)
from app.schemas.review import Label
from app.services import gold
from app.services.ai_settings import effective_config
from app.services.quality import quality
from workers.runtime import log

router = APIRouter()


def _enqueue(eval_id: int) -> bool:
    try:
        from workers.queues import enqueue_eval

        return enqueue_eval(eval_id)
    except Exception as e:  # noqa: BLE001
        log.warning("eval.enqueue_failed", eval_id=eval_id, error=type(e).__name__)
        return False


@router.get("/quality", response_model=QualityRead)
async def model_quality(
    session: SessionDep, user: CurrentUser, days: int = Query(30, ge=1, le=365)
) -> QualityRead:
    return await quality(session, user.id, days, await effective_config(session))


@router.get("/gold", response_model=GoldStatus)
async def gold_status(session: SessionDep, user: CurrentUser) -> GoldStatus:
    total, labeled = await gold.counts(session, user.id)
    refs = gold.configured_models(await effective_config(session))
    return GoldStatus(
        total=total, labeled=labeled, models=[GoldModel(ref=r, paid=gold.is_paid(r)) for r in refs]
    )


@router.post("/gold/sample")
async def gold_sample(body: GoldSample, session: SessionDep, user: CurrentUser) -> dict[str, int]:
    return {"added": await gold.sample(session, user.id, body.count)}


@router.get("/gold/next", response_model=GoldNext | None)
async def gold_next(session: SessionDep, user: CurrentUser) -> GoldNext | None:
    """다음 문장. 모델 판정은 보여주지 않는다 (사람이 따라가지 않게)."""
    g = await gold.next_item(session, user.id)
    return g and GoldNext(id=g.id, platform=g.platform, context=g.context, body=g.body)


@router.put("/gold/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def gold_label(item_id: int, body: Label, session: SessionDep, user: CurrentUser) -> None:
    await gold.label(session, user.id, item_id, body)


@router.delete("/gold/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def gold_remove(item_id: int, session: SessionDep, user: CurrentUser) -> None:
    await gold.remove(session, user.id, item_id)


@router.get("/evals", response_model=list[EvalRead])
async def evals(session: SessionDep, user: CurrentUser) -> list[GoldEval]:
    rows = await session.execute(
        select(GoldEval).where(GoldEval.owner_id == user.id).order_by(GoldEval.id.desc()).limit(50)
    )
    return list(rows.scalars())


@router.post("/evals", response_model=EvalRead, status_code=status.HTTP_202_ACCEPTED)
async def create_eval(body: EvalCreate, session: SessionDep, user: CurrentUser) -> GoldEval:
    """정답을 붙인 문장 전체를 이 모델로 판정하고 채점한다. 하루 한도를 같이 쓴다."""
    eval_id = await gold.start_eval(session, user.id, body.model, await effective_config(session))
    ev = await session.get(GoldEval, eval_id)
    if not _enqueue(eval_id):
        ev.status, ev.error = "failed", "작업 큐에 넣지 못했습니다."
        await session.commit()
    await session.refresh(ev)
    return ev
