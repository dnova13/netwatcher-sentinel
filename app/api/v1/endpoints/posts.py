from typing import Literal

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.schemas.post import CommentRead, PostRead
from app.services import query

router = APIRouter()


@router.get("", response_model=list[PostRead])
async def list_posts(
    session: SessionDep,
    user: CurrentUser,
    target_id: int | None = Query(None, alias="target"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> list[PostRead]:
    return await query.list_posts(session, user.id, offset, limit, target_id)


@router.get("/{post_id}/comments", response_model=list[CommentRead])
async def list_comments(
    post_id: int,
    session: SessionDep,
    user: CurrentUser,
    polarity: Literal["긍정", "부정", "중립"] | None = None,
    include_deleted: bool = False,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
) -> list[CommentRead]:
    """댓글 또는 게시판 글 목록 (작성자 정보는 반환하지 않음)."""
    return await query.list_comments(
        session, user.id, post_id, offset, limit, polarity, include_deleted
    )
