"""사람 검토 큐 (db 모드)."""

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.schemas.review import Label, ReviewPage
from app.services import review

router = APIRouter()


@router.get("/queue", response_model=ReviewPage)
async def queue(
    session: SessionDep, user: CurrentUser, limit: int = Query(50, ge=1, le=200)
) -> ReviewPage:
    return await review.list_open(session, user.id, limit)


@router.post("/{review_id}/resolve")
async def resolve(review_id: int, body: Label, session: SessionDep, user: CurrentUser) -> dict:
    """사람의 판정으로 확정한다. 법적 플래그를 붙였으면 법적 검토로도 보낸다."""
    from workers import queues

    created = await review.resolve(session, user.id, review_id, body)
    for cid in created:
        queues.try_enqueue_evidence(cid)
    return {"candidate_ids": created}
