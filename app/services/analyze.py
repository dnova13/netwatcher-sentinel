"""local 모드 1회 분석 (설계서 v3 3.1, 11장). 서버는 아무것도 저장하지 않는다.

링크 1개를 수집(최신순 최대 1,000건)하고 분류한 결과를 이벤트로 흘려보낸다.
이벤트: meta → progress(collect) → progress(classify) + items ... → done | error

작성자 표기는 법적 플래그가 붙은 항목에만 담는다 (법적 검토 목록용).
"""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import structlog

from app.core.config import settings
from app.services import budget
from app.services.budget_redis import RedisBudget
from classifiers import factory
from classifiers.base import Classifier, ClassifierError, Context, Item
from classifiers.batch import Outcome, classify_items
from classifiers.chain import BudgetGate, FallbackClassifier
from classifiers.config import ClassifierConfig, get_config
from collectors import registry
from collectors.base import CollectorError, CommentRaw, FetchResult, QuotaExceededError

log = structlog.get_logger()

Event = tuple[str, dict[str, Any] | list[dict[str, Any]]]

YOUTUBE_RESERVE_UNITS = 20
RATE_LIMIT_WAITS = (15, 30, 60)  # 429 를 받으면 기다렸다가 같은 배치를 다시 시도


class AnalyzeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message
        super().__init__(message)


def _item_payload(raw: CommentRaw, outcome: Outcome | None) -> dict[str, Any]:
    r = outcome.result if outcome else None
    payload: dict[str, Any] = {
        "external_id": raw.external_id,
        "kind": raw.kind,
        "url": raw.url,
        "parent_external_id": raw.parent_external_id,
        "body": raw.body,
        "posted_at": raw.posted_at.isoformat() if raw.posted_at else None,
        "status": outcome.status if outcome else "error",
        "classification": r.model_dump(mode="json", exclude={"idx"}) if r else None,
    }
    if r is not None and r.legal_flag:
        payload["author"] = {
            "display": raw.author_display,
            "platform_id": raw.author_platform_id,
        }
    return payload


def summarize(outcomes: list[Outcome]) -> dict[str, Any]:
    ok = [o.result for o in outcomes if o.status == "ok" and o.result]
    return {
        "classified": len(ok),
        "failed": len(outcomes) - len(ok),
        "polarity": {p: sum(1 for r in ok if r.polarity == p) for p in ("긍정", "부정", "중립")},
        "emotions": dict(Counter(e for r in ok for e in r.emotions).most_common()),
        "intensity": {str(i): sum(1 for r in ok if r.intensity == i) for i in (1, 2, 3)},
        "legal_flags": dict(Counter(r.legal_flag for r in ok if r.legal_flag).most_common()),
    }


async def _fetch_with_progress(adapter, url: str, limit: int, events: asyncio.Queue) -> FetchResult:
    def on_progress(n: int) -> None:
        events.put_nowait(("progress", {"stage": "collect", "done": n, "total": limit}))

    return await adapter.fetch(url, limit=limit, on_progress=on_progress)


async def analyze_stream(
    url: str,
    limit: int | None = None,
    store: RedisBudget | None = None,
    classifier: Classifier | None = None,
    cfg: ClassifierConfig | None = None,
) -> AsyncIterator[Event]:
    limit = min(limit or settings.MAX_ITEMS_PER_ANALYSIS, settings.MAX_ITEMS_PER_ANALYSIS)
    cfg = cfg or get_config()
    owns_store = store is None
    store = store or RedisBudget()
    try:
        try:
            adapter = registry.resolve(url.strip())
        except registry.UnsupportedSiteError as e:
            raise AnalyzeError("UNSUPPORTED_SITE", str(e)) from e
        normalized = adapter.normalize_url(url.strip())
        # 수집 전에 분류기를 준비한다 (키가 없으면 YouTube 쿼터를 쓰기 전에 실패)
        try:
            if classifier is None:
                classifier = factory.build_chain(cfg, store)
            elif not isinstance(classifier, FallbackClassifier):
                # 직접 받은 분류기도 같은 예산 관문을 거치게 한다
                classifier = FallbackClassifier([classifier], BudgetGate(cfg, store))
        except ClassifierError as e:
            raise AnalyzeError("CLASSIFIER_UNAVAILABLE", str(e)) from e

        # ---- 수집 ----
        if adapter.platform == "youtube":
            used = await store.get(budget.YOUTUBE_UNITS)
            if used + YOUTUBE_RESERVE_UNITS > settings.YOUTUBE_DAILY_UNITS:
                raise AnalyzeError(
                    "QUOTA", "오늘 YouTube 쿼터를 거의 다 썼습니다. 내일 다시 시도하세요."
                )

        progress: asyncio.Queue = asyncio.Queue()
        task = asyncio.create_task(_fetch_with_progress(adapter, normalized, limit, progress))
        while not task.done():
            try:
                yield await asyncio.wait_for(progress.get(), timeout=0.5)
            except TimeoutError:
                continue
        while not progress.empty():
            yield progress.get_nowait()
        try:
            result = task.result()
            units = result.cost_units
        except QuotaExceededError as e:
            units = getattr(adapter, "last_units", 0)
            raise AnalyzeError("QUOTA", str(e)) from e
        except CollectorError as e:
            units = getattr(adapter, "last_units", 0)
            raise AnalyzeError("COLLECT_FAILED", str(e)) from e
        finally:
            # 실패해도 이미 쓴 쿼터는 기록한다
            if adapter.platform == "youtube":
                await store.add(budget.YOUTUBE_UNITS, units)

        raws = [c for c in result.comments if c.body.strip()]
        yield (
            "meta",
            {
                "url": normalized,
                "platform": adapter.platform,
                "kind": result.kind,
                "post": {
                    "external_id": result.post.external_id,
                    "url": result.post.url,
                    "title": result.post.title,
                    "posted_at": result.post.posted_at.isoformat()
                    if result.post.posted_at
                    else None,
                },
                "total": len(raws),
                "limit": limit,
                "limit_reached": result.limit_reached,
                "model": getattr(classifier, "label", f"{classifier.provider}:{classifier.model}"),
                "prompt_version": cfg.prompt_version,
            },
        )

        # ---- 분류 (배치마다 결과를 바로 보낸다) ----
        context = Context(platform=adapter.platform, text=result.post.context())
        size = cfg.classifier.batch_size
        all_outcomes: list[Outcome] = []
        stopped: str | None = None
        for start in range(0, len(raws), size):
            chunk = raws[start : start + size]
            items = [Item(key=(start + i, 1), text=c.body) for i, c in enumerate(chunk)]
            for wait in (*RATE_LIMIT_WAITS, None):
                run = await classify_items(classifier, items, context, size)
                if run.stopped != "rate_limited" or wait is None:
                    break
                yield ("progress", {"stage": "waiting", "seconds": wait, "reason": "rate_limited"})
                await asyncio.sleep(wait)
            by_idx = {o.key[0]: o for o in run.outcomes}
            all_outcomes.extend(run.outcomes)
            # 한도로 멈춰 손대지 못한 항목은 보내지 않는다 (멈춘 이유는 done.stopped 로 알림)
            sent = [
                _item_payload(c, by_idx[start + i])
                for i, c in enumerate(chunk)
                if start + i in by_idx
            ]
            if sent:
                yield ("items", sent)
            yield (
                "progress",
                {"stage": "classify", "done": min(start + size, len(raws)), "total": len(raws)},
            )
            if run.stopped:
                stopped = run.stopped
                break

        yield (
            "done",
            {
                "summary": summarize(all_outcomes),
                "limit_reached": result.limit_reached,
                "stopped": stopped,  # None | budget(일일 한도) | rate_limited
                "analyzed_at": datetime.now(UTC).isoformat(),
            },
        )
    except AnalyzeError as e:
        yield ("error", {"code": e.code, "message": e.message})
    except Exception:
        # 스트림이 말없이 끊기지 않게 오류 이벤트로 끝낸다 (자세한 내용은 서버 로그)
        log.exception("analyze.failed")
        yield ("error", {"code": "INTERNAL", "message": "분석 중 오류가 발생했습니다."})
    finally:
        if owns_store:
            await store.aclose()
