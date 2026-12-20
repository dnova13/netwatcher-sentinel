"""자동 수집 작업을 큐에 넣고 스케줄러에 붙인다."""

from sqlalchemy import text

from app.db.session import AsyncSessionLocal
from workers.queues import COLLECT, enqueue_once
from workers.runtime import log, run_async


def collect_job_id(target_id: int) -> str:
    return f"collect-{target_id}"


def enqueue_collect(target_id: int) -> bool:
    return enqueue_once(
        COLLECT, "autocollect.collect.collect_target", collect_job_id(target_id), target_id
    )


async def _due_targets() -> list[int]:
    async with AsyncSessionLocal() as s:
        rows = await s.execute(
            text("SELECT id FROM watch_targets WHERE active AND next_poll_at <= now() LIMIT 200")
        )
        return [r[0] for r in rows]


def poll_targets() -> None:
    queued = [t for t in run_async(_due_targets) if enqueue_collect(t)]
    if queued:
        log.info("scheduler.collect", queued=len(queued))


def register(sched) -> None:
    """1분마다 읽을 때가 된 대상이 있는지 본다. 실제로 읽는 간격은 policy 가 정한다."""
    sched.add_job(poll_targets, "interval", minutes=1, id="poll_targets", max_instances=1)
    poll_targets()
