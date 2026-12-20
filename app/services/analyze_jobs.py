"""local 모드 분석을 요청과 분리해 뒤에서 돌린다.

화면을 새로고침하거나 닫아도 분석이 계속되고, 브라우저는 작업 번호로 다시 물어 결과를 받아 간다.
결과는 이 프로세스의 메모리에만 두고 파일이나 DB 에는 쓰지 않는다. 브라우저가 받아 가면 바로 지우고,
받아 가지 않아도 끝난 뒤 KEEP_SECONDS 가 지나면 지운다. 서버를 끄면 사라진다.

메모리를 쓰므로 API 서버는 프로세스 하나로 띄워야 한다 (uvicorn --workers 1, 기본값).
"""

import asyncio
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.core.exceptions import AppError, NotFoundError
from app.services.analyze import Event

log = structlog.get_logger()

KEEP_SECONDS = 24 * 60 * 60  # 끝난 결과를 받아 가지 않을 때 들고 있는 시간
MAX_RUNNING = 5  # 동시에 돌리는 분석 수
MAX_KEPT = 50  # 받아 가지 않은 결과 수. 넘으면 오래된 것부터 지운다


class AlreadyRunningError(AppError):
    status_code = 409
    code = "ALREADY_RUNNING"


class TooManyJobsError(AppError):
    status_code = 429
    code = "TOO_MANY_JOBS"


@dataclass
class Job:
    owner: str  # 시작한 곳(IP). 한 곳에서 한 번에 하나만 돌린다
    events: list[Event] = field(default_factory=list)  # meta, items, done | error
    progress: dict[str, Any] | None = None  # 진행률은 마지막 것만 둔다
    finished: bool = False
    task: asyncio.Task | None = None
    expiry: asyncio.TimerHandle | None = None


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def start(self, events: AsyncIterator[Event], owner: str) -> str:
        """분석을 시작하고 작업 번호를 준다. 번호를 아는 브라우저만 결과를 볼 수 있다."""
        running = [j for j in self._jobs.values() if not j.finished]
        if any(j.owner == owner for j in running):
            raise AlreadyRunningError(
                "이미 분석 중입니다. 한 번에 하나만 분석할 수 있으니 끝난 뒤에 다시 시도하세요."
            )
        if len(running) >= MAX_RUNNING:
            raise TooManyJobsError("지금 돌고 있는 분석이 많습니다. 잠시 뒤 다시 시도하세요.")
        job_id = secrets.token_urlsafe(32)
        job = self._jobs[job_id] = Job(owner)
        job.task = asyncio.create_task(self._run(job_id, job, events))
        return job_id

    def read(self, job_id: str, after: int = 0) -> dict[str, Any]:
        """after 번째 이벤트부터 돌려준다. 새로고침한 브라우저는 0 부터 다시 받는다."""
        job = self._get(job_id)
        return {
            "events": [{"event": e, "data": d} for e, d in job.events[after:]],
            "next": len(job.events),
            "progress": job.progress,
            "finished": job.finished,
        }

    def remove(self, job_id: str) -> None:
        """결과를 받아 갔거나 취소했을 때. 돌고 있으면 멈춘다."""
        self._get(job_id)
        self._drop(job_id)

    async def close(self) -> None:
        tasks = [j.task for j in self._jobs.values() if j.task and not j.task.done()]
        for job_id in list(self._jobs):
            self._drop(job_id)
        await asyncio.gather(*tasks, return_exceptions=True)

    def _get(self, job_id: str) -> Job:
        job = self._jobs.get(job_id)
        if job is None:
            raise NotFoundError("분석 작업을 찾을 수 없습니다.")
        return job

    def _drop(self, job_id: str) -> None:
        job = self._jobs.pop(job_id, None)
        if job is None:
            return
        if job.expiry:
            job.expiry.cancel()
        if job.task and not job.task.done():
            job.task.cancel()

    async def _run(self, job_id: str, job: Job, events: AsyncIterator[Event]) -> None:
        try:
            async for event, data in events:
                if event == "progress":
                    job.progress = data
                else:
                    job.events.append((event, data))
        except Exception:
            log.exception("analyze.job_failed")
        if not job.events or job.events[-1][0] not in ("done", "error"):
            job.events.append(
                ("error", {"code": "INTERNAL", "message": "분석 중 오류가 발생했습니다."})
            )
        job.finished = True
        job.expiry = asyncio.get_running_loop().call_later(KEEP_SECONDS, self._drop, job_id)
        kept = [i for i, j in self._jobs.items() if j.finished]
        for old in kept[:-MAX_KEPT]:
            self._drop(old)


jobs = JobStore()
