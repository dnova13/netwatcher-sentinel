"""감시 대상(링크) 등록·조회·변경 (설계서 11장)."""

from fastapi import APIRouter, Query, status

from app.api.deps import TargetServiceDep
from app.core.config import settings
from app.core.exceptions import ConflictError
from app.models import Source, WatchTarget
from app.schemas.target import TargetCreate, TargetCreated, TargetRead, TargetUpdate
from collectors.registry import AUTO_COLLECT_OFF, MANUAL
from workers.runtime import log

router = APIRouter()


def _read(target: WatchTarget, source: Source) -> TargetRead:
    return TargetRead.model_validate(
        {
            **{c: getattr(target, c) for c in TargetRead.model_fields if c != "adapter"},
            "adapter": source.adapter,
        }
    )


def _enqueue(target_id: int) -> bool:
    """큐 등록 실패(Redis 중단 등)는 요청 실패로 보지 않는다. 스케줄러가 1분 안에 다시 넣는다."""
    try:
        from autocollect.jobs import enqueue_collect

        return enqueue_collect(target_id)
    except Exception as e:  # noqa: BLE001
        log.warning("targets.enqueue_failed", target_id=target_id, error=type(e).__name__)
        return False


@router.post("", response_model=TargetCreated, status_code=status.HTTP_201_CREATED)
async def create_target(data: TargetCreate, service: TargetServiceDep) -> TargetCreated:
    target, source = await service.create(data)
    queued = _enqueue(target.id)
    return TargetCreated(**_read(target, source).model_dump(), collect_queued=queued)


@router.get("", response_model=list[TargetRead])
async def list_targets(
    service: TargetServiceDep,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> list[TargetRead]:
    return [_read(t, s) for t, s in await service.list(offset, limit)]


@router.get("/{target_id}", response_model=TargetRead)
async def get_target(target_id: int, service: TargetServiceDep) -> TargetRead:
    return _read(*await service.get(target_id))


@router.patch("/{target_id}", response_model=TargetRead)
async def update_target(
    target_id: int, data: TargetUpdate, service: TargetServiceDep
) -> TargetRead:
    return _read(*await service.update(target_id, data))


@router.post("/{target_id}/poll", status_code=status.HTTP_202_ACCEPTED)
async def poll_now(target_id: int, service: TargetServiceDep) -> dict[str, bool]:
    """다음 주기를 기다리지 않고 바로 수집한다."""
    _, source = await service.get(target_id)
    if source.adapter == MANUAL:
        raise ConflictError("직접 붙여넣은 글은 자동으로 수집하지 않습니다.")
    if not settings.AUTO_COLLECT:
        raise ConflictError(AUTO_COLLECT_OFF)
    return {"queued": _enqueue(target_id)}
