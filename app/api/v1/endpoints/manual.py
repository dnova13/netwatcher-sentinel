"""직접 붙여넣기 (db 모드)."""

from fastapi import APIRouter, status

from app.api.deps import CurrentUser, SessionDep
from app.schemas.manual import ManualCreate, ManualResult
from app.services.manual import add_items
from workers.runtime import log

router = APIRouter()


def _enqueue(post_id: int) -> bool:
    """큐 등록이 실패해도 저장은 끝났다. 스케줄러가 몇 분 안에 미분류 글을 다시 넣는다."""
    try:
        from workers.queues import enqueue_classify

        return enqueue_classify(post_id)
    except Exception as e:  # noqa: BLE001
        log.warning("manual.enqueue_failed", post_id=post_id, error=type(e).__name__)
        return False


@router.post("", response_model=ManualResult, status_code=status.HTTP_201_CREATED)
async def paste(data: ManualCreate, session: SessionDep, user: CurrentUser) -> ManualResult:
    """사용자가 옮겨 적은 글을 저장하고 분류한다. 서버는 그 사이트에 접속하지 않는다."""
    out = await add_items(session, user.id, data)
    if out.added:
        out.classify_queued = _enqueue(out.post_id)
    return out
