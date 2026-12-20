"""자동 수집 작업: 감시 대상 1개를 수집하고 저장한 뒤 분류 작업을 넣는다."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models import AnalysisRun, Source, WatchTarget
from app.services import budget
from app.services.ingest import ingest
from app.services.site import BROKEN_AFTER, verified_profile
from autocollect.policy import clamp, next_interval, refusal
from collectors import registry
from collectors.base import CollectorError, QuotaExceededError
from collectors.generic import EmptyResultError, ExtractRules, GenericAdapter
from collectors.http import BlockedError, RobotsDisallowedError
from workers.runtime import log, run_async

BLOCKED_RETRY = timedelta(hours=6)
SITE_CHANGED = "사이트 구조가 바뀐 것 같습니다. 같은 링크를 다시 분석해 주세요."

# 한 번 수집에 쓸 것으로 예상하는 최소 쿼터. 이보다 적게 남으면 다음 날로 미룬다
YOUTUBE_RESERVE_UNITS = 20


def _finish(run: AnalysisRun, status: str, error: str | None = None, **counts) -> None:
    run.status = status
    run.error = error
    run.finished_at = datetime.now(UTC)
    for k, v in counts.items():
        setattr(run, k, v)


async def _collect(target_id: int) -> dict:
    if not settings.AUTO_COLLECT:
        return {"skipped": "auto_collect_off"}
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session:
        target = await session.get(WatchTarget, target_id)
        if target is None or not target.active:
            return {"skipped": "inactive"}
        source = (
            await session.execute(select(Source).where(Source.id == target.source_id))
        ).scalar_one()
        if source.adapter == registry.MANUAL:
            return {"skipped": "manual"}  # 직접 붙여넣은 글: 서버가 접속하지 않는다
        profile = None
        if source.adapter == registry.GENERIC:
            profile = await verified_profile(session, target.owner_id, source.domain or "")
            if profile is None:
                target.active = False
                target.last_error = SITE_CHANGED
                await session.commit()
                return {"skipped": "no_profile"}
            adapter = GenericAdapter(ExtractRules.model_validate(profile.rules))
        else:
            adapter = registry.by_name(source.adapter)
        if reason := refusal(adapter.platform):
            target.active = False
            target.last_error = reason
            await session.commit()
            return {"skipped": "manual_only"}
        run = AnalysisRun(target_id=target.id, status="running")
        session.add(run)

        if adapter.platform == "youtube":
            used = await budget.get(session, budget.YOUTUBE_UNITS)
            if used + YOUTUBE_RESERVE_UNITS > settings.YOUTUBE_DAILY_UNITS:
                target.next_poll_at = budget.next_reset(budget.YOUTUBE_UNITS)
                target.last_error = "YouTube 일일 쿼터 부족, 초기화 후 재시도"
                _finish(run, "skipped", target.last_error)
                await session.commit()
                return {"skipped": "quota"}

        try:
            # 최신순 최대 MAX_ITEMS_PER_ANALYSIS 건 (설계서 v3 1.3)
            result = await adapter.fetch(
                target.normalized_url, limit=settings.MAX_ITEMS_PER_ANALYSIS
            )
        except QuotaExceededError as e:
            await budget.add(session, budget.YOUTUBE_UNITS, getattr(adapter, "last_units", 0))
            target.next_poll_at = budget.next_reset(budget.YOUTUBE_UNITS)
            target.last_error = str(e)
            _finish(run, "skipped", str(e))
            await session.commit()
            log.warning("collect.quota", target_id=target_id)
            return {"skipped": "quota"}
        except CollectorError as e:
            if adapter.platform == "youtube":
                await budget.add(session, budget.YOUTUBE_UNITS, getattr(adapter, "last_units", 0))
            target.last_polled_at = now
            target.last_error = str(e)
            if profile is not None and isinstance(e, EmptyResultError):
                profile.empty_count += 1
                if profile.empty_count >= BROKEN_AFTER:
                    profile.status = "broken"
                    target.active = False
                    target.last_error = SITE_CHANGED
                    log.warning("site_profile.broken", domain=profile.domain)
            if isinstance(e, RobotsDisallowedError):
                # 사이트가 수집을 허락하지 않는 주소: 다시 시도해도 같으므로 감시를 끈다
                target.active = False
            elif isinstance(e, BlockedError):
                # 차단은 우회하지 않는다. 한참 뒤에 한 번 다시 확인한다
                target.next_poll_at = now + BLOCKED_RETRY
            else:
                target.next_poll_at = now + clamp(target.poll_interval)
            _finish(run, "error", str(e))
            await session.commit()
            log.warning("collect.failed", target_id=target_id, error=str(e))
            return {"error": str(e)}

        if adapter.platform == "youtube":
            await budget.add(session, budget.YOUTUBE_UNITS, result.cost_units)
        if profile is not None:
            profile.empty_count = 0
        stats = await ingest(session, source, result, target_id=target.id)

        interval = next_interval(target.poll_interval, result.post.posted_at, now)
        target.last_polled_at = now
        target.last_error = None
        if interval is None:
            target.active = False
        else:
            target.next_poll_at = now + interval
        _finish(
            run,
            "ok",
            item_count=stats.total,
            new_count=stats.new,
            changed_count=stats.changed,
            deleted_count=stats.deleted,
            limit_reached=result.limit_reached,
        )
        await session.commit()

    summary = {
        "post_id": stats.post_id,
        "total": stats.total,
        "new": stats.new,
        "changed": stats.changed,
        "deleted": stats.deleted,
        "limit_reached": result.limit_reached,
        "units": result.cost_units,
    }
    # 본문·작성자는 로그에 남기지 않는다 (설계서 13장)
    log.info("collect.done", target_id=target_id, **summary)
    if stats.to_classify:
        from workers.queues import enqueue_classify

        enqueue_classify(stats.post_id)
    return summary


def collect_target(target_id: int) -> dict:
    return run_async(lambda: _collect(target_id))
