"""처음 보는 사이트 분석과 확인 (db 모드)."""

from fastapi import APIRouter, status

from app.api.deps import CurrentUser, SessionDep
from app.schemas.site import SiteAnalyze, SiteProfileRead, SiteVerify
from app.services.site import SiteError, SiteService, read
from workers.runtime import log

router = APIRouter()


def _enqueue(profile_id: int) -> bool:
    try:
        from workers.queues import enqueue_site_learn

        return enqueue_site_learn(profile_id)
    except Exception as e:  # noqa: BLE001
        log.warning("sites.enqueue_failed", profile_id=profile_id, error=type(e).__name__)
        return False


@router.post("", response_model=SiteProfileRead, status_code=status.HTTP_202_ACCEPTED)
async def analyze(body: SiteAnalyze, session: SessionDep, user: CurrentUser) -> SiteProfileRead:
    """댓글 위치를 찾는 작업을 시작한다. 결과는 GET 으로 확인한다."""
    profile = await SiteService(session, user.id).analyze(body.url)
    if not _enqueue(profile.id):
        profile.status, profile.fail_reason = "failed", "작업 큐에 넣지 못했습니다."
        await session.commit()
        raise SiteError("지금은 분석할 수 없습니다. 잠시 후 다시 해 주세요.")
    return read(profile)


@router.get("/{profile_id}", response_model=SiteProfileRead)
async def get_profile(profile_id: int, session: SessionDep, user: CurrentUser) -> SiteProfileRead:
    return read(await SiteService(session, user.id).get(profile_id))


@router.post("/{profile_id}/verify", response_model=SiteProfileRead)
async def verify(
    profile_id: int, body: SiteVerify, session: SessionDep, user: CurrentUser
) -> SiteProfileRead:
    """미리보기를 본 사람이 맞는 후보를 고른다. 이후 같은 사이트 링크는 바로 등록된다."""
    return read(await SiteService(session, user.id).verify(profile_id, body.candidate))
