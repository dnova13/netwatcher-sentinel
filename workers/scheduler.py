"""주기 작업 스케줄러 (별도 프로세스): python -m workers.scheduler

- 3분마다: 미분류 댓글이 남은 게시글을 classify 큐에 넣는다 (시간 제한·한도·장애 후 복구)
- 5분마다: 대기 중이거나 도중에 멈춘 증거를 evidence 큐에 다시 넣는다 (장애 후 복구)
- 10분마다: 대시보드 집계 뷰(mv_daily_sentiment) 갱신
- 1시간마다: 확인하지 않은 사이트 분석 미리보기 정리
- 매일 03:17: 만료된 작성자 원본 표기 삭제
"""

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import text

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from workers.queues import enqueue_classify, enqueue_evidence
from workers.runtime import log, run_async

PENDING_POSTS_SQL = text("""
    SELECT DISTINCT c.post_id
    FROM comments c
    JOIN comment_versions v ON v.comment_id = c.id AND v.version = c.current_version
    LEFT JOIN classification_final f ON f.comment_id = c.id AND f.version = c.current_version
    WHERE f.comment_id IS NULL AND c.deleted_at IS NULL AND v.body IS NOT NULL
    LIMIT 200
""")

# 20분 넘게 '확보 중'이면 워커가 죽은 것으로 본다 (캡처 작업 제한 시간보다 길게 잡는다)
PENDING_EVIDENCE_SQL = text("""
    SELECT id FROM legal_candidates
    WHERE evidence_status = 'pending'
       OR (evidence_status = 'capturing'
           AND coalesce(updated_at, created_at) < now() - interval '20 minutes')
    ORDER BY id
    LIMIT 200
""")


async def _pending_posts() -> list[int]:
    async with AsyncSessionLocal() as s:
        return [r[0] for r in await s.execute(PENDING_POSTS_SQL)]


async def _pending_evidence() -> list[int]:
    async with AsyncSessionLocal() as s:
        return [r[0] for r in await s.execute(PENDING_EVIDENCE_SQL)]


async def _refresh_mv() -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_daily_sentiment"))
        await s.commit()


async def _purge_authors() -> int:
    async with AsyncSessionLocal() as s:
        res = await s.execute(text("DELETE FROM comment_authors_raw WHERE expires_at < now()"))
        await s.commit()
        return res.rowcount or 0


def retry_pending() -> None:
    queued = [p for p in run_async(_pending_posts) if enqueue_classify(p)]
    if queued:
        log.info("scheduler.classify", queued=len(queued))


async def _purge_previews() -> int:
    """사이트 분석 미리보기(남의 글)를 하루 뒤 지우고, 중간에 죽은 분석은 실패로 바꾼다."""
    async with AsyncSessionLocal() as s:
        res = await s.execute(
            text("""
            UPDATE site_profiles SET candidates = NULL, status = 'failed',
                   fail_reason = '확인하지 않고 하루가 지나 지웠습니다. 다시 분석해 주세요.'
            WHERE (status = 'draft' AND created_at < now() - interval '1 day')
               OR (status = 'analyzing' AND created_at < now() - interval '1 hour')
            """)
        )
        await s.commit()
        return res.rowcount or 0


def purge_previews() -> None:
    if n := run_async(_purge_previews):
        log.info("scheduler.purge_previews", count=n)


def retry_evidence() -> None:
    queued = [c for c in run_async(_pending_evidence) if enqueue_evidence(c)]
    if queued:
        log.info("scheduler.evidence", queued=len(queued))


def refresh_views() -> None:
    run_async(_refresh_mv)


def purge_authors() -> None:
    log.info("scheduler.purge_authors", deleted=run_async(_purge_authors))


def main() -> None:
    if not settings.is_db_mode:
        # local 모드는 주기 감시가 없고 서버가 저장하지 않으므로 스케줄러가 필요 없다
        raise SystemExit("STORAGE_MODE=local 에서는 스케줄러를 실행하지 않습니다 (db 모드 전용).")
    sched = BlockingScheduler(timezone="Asia/Seoul")
    sched.add_job(retry_pending, "interval", minutes=3, id="retry_pending", max_instances=1)
    sched.add_job(retry_evidence, "interval", minutes=5, id="retry_evidence", max_instances=1)
    sched.add_job(refresh_views, "interval", minutes=10, id="refresh_views", max_instances=1)
    sched.add_job(purge_authors, "cron", hour=3, minute=17, id="purge_authors")
    sched.add_job(purge_previews, "interval", hours=1, id="purge_previews", max_instances=1)
    log.info("scheduler.start")
    if settings.AUTO_COLLECT:
        from autocollect.jobs import register

        register(sched)
    sched.start()


if __name__ == "__main__":
    main()
