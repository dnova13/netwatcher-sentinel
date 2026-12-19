"""주기 작업 스케줄러 (별도 프로세스): python -m workers.scheduler

- 1분마다: 수집 시각이 된 감시 대상을 collect 큐에 넣는다
- 10분마다: 미분류 댓글이 남은 게시글을 classify 큐에 넣는다 (한도 소진·장애 후 복구)
- 10분마다: 대시보드 집계 뷰(mv_daily_sentiment) 갱신
- 매일 03:17: 만료된 작성자 원본 표기 삭제
"""

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import text

from app.db.session import AsyncSessionLocal
from workers.queues import enqueue_classify, enqueue_collect
from workers.runtime import log, run_async

PENDING_POSTS_SQL = text("""
    SELECT DISTINCT c.post_id
    FROM comments c
    JOIN comment_versions v ON v.comment_id = c.id AND v.version = c.current_version
    LEFT JOIN classification_final f ON f.comment_id = c.id AND f.version = c.current_version
    WHERE f.comment_id IS NULL AND c.deleted_at IS NULL AND v.body IS NOT NULL
    LIMIT 200
""")


async def _due_targets() -> list[int]:
    async with AsyncSessionLocal() as s:
        rows = await s.execute(
            text("SELECT id FROM watch_targets WHERE active AND next_poll_at <= now() LIMIT 200")
        )
        return [r[0] for r in rows]


async def _pending_posts() -> list[int]:
    async with AsyncSessionLocal() as s:
        return [r[0] for r in await s.execute(PENDING_POSTS_SQL)]


async def _refresh_mv() -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_daily_sentiment"))
        await s.commit()


async def _purge_authors() -> int:
    async with AsyncSessionLocal() as s:
        res = await s.execute(text("DELETE FROM comment_authors_raw WHERE expires_at < now()"))
        await s.commit()
        return res.rowcount or 0


def poll_targets() -> None:
    queued = [t for t in run_async(_due_targets) if enqueue_collect(t)]
    if queued:
        log.info("scheduler.collect", queued=len(queued))


def retry_pending() -> None:
    queued = [p for p in run_async(_pending_posts) if enqueue_classify(p)]
    if queued:
        log.info("scheduler.classify", queued=len(queued))


def refresh_views() -> None:
    run_async(_refresh_mv)


def purge_authors() -> None:
    log.info("scheduler.purge_authors", deleted=run_async(_purge_authors))


def main() -> None:
    from app.core.config import settings

    if not settings.is_db_mode:
        # local 모드는 주기 감시가 없고 서버가 저장하지 않으므로 스케줄러가 필요 없다
        raise SystemExit("STORAGE_MODE=local 에서는 스케줄러를 실행하지 않습니다 (db 모드 전용).")
    sched = BlockingScheduler(timezone="Asia/Seoul")
    sched.add_job(poll_targets, "interval", minutes=1, id="poll_targets", max_instances=1)
    sched.add_job(retry_pending, "interval", minutes=10, id="retry_pending", max_instances=1)
    sched.add_job(refresh_views, "interval", minutes=10, id="refresh_views", max_instances=1)
    sched.add_job(purge_authors, "cron", hour=3, minute=17, id="purge_authors")
    log.info("scheduler.start")
    poll_targets()
    sched.start()


if __name__ == "__main__":
    main()
