from datetime import date

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.schemas.post import SentimentStats
from app.services import query

router = APIRouter()


@router.get("/sentiment", response_model=SentimentStats)
async def sentiment(
    session: SessionDep,
    user: CurrentUser,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    target_id: int | None = Query(None, alias="target"),
    post_id: int | None = Query(None, alias="post"),
) -> SentimentStats:
    """내 감시 대상의 감정 분포와 일별 추이 (날짜는 한국 시간 기준 작성일)."""
    return await query.sentiment_stats(session, user.id, date_from, date_to, target_id, post_id)
