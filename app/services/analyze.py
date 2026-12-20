"""local 모드 1회 분석 (설계서 v3 3.1, 11장). 서버는 저장하지 않는다.

링크 1개를 수집(최신순 최대 1,000건)하고 분류한 결과를 이벤트로 낸다 (받는 쪽은 analyze_jobs).
이벤트: meta → progress(collect) → progress(classify) + items ... → done | error

작성자 표기는 법적 플래그가 붙은 항목에만 담는다 (법적 검토 목록용).
"""

import asyncio
import time
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from app.core.config import settings
from app.services import ai_settings, budget
from app.services.admin_store import RedisStore
from app.services.budget_redis import RedisBudget
from classifiers import factory
from classifiers.base import Classifier, ClassifierError, Context, Item
from classifiers.batch import Outcome, classify_items
from classifiers.chain import BudgetGate, FallbackClassifier
from classifiers.config import ClassifierConfig
from collectors import registry
from collectors.base import (
    CollectorError,
    CommentRaw,
    FailReason,
    FetchResult,
    ItemKind,
    PostRaw,
    QuotaExceededError,
)
from collectors.generic import normalize_url

log = structlog.get_logger()

Event = tuple[str, dict[str, Any] | list[dict[str, Any]]]

YOUTUBE_RESERVE_UNITS = 20
RATE_LIMIT_WAITS = (15, 30, 60)  # 429 를 받으면 기다렸다가 같은 배치를 다시 시도
SINGLE_EXTRA_WAITS = (60,) * 5  # AI 하나만 쓸 때는 대신할 AI 가 없으므로 더 기다린다


class AnalyzeError(Exception):
    def __init__(self, code: str, message: str, reason: FailReason | None = None) -> None:
        # reason: 링크로 읽지 못한 이유. 있으면 화면이 이유에 맞는 안내를 보여준다
        self.code, self.message, self.reason = code, message, reason
        super().__init__(message)

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.reason:
            body["reason"] = self.reason
        return body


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


def judged_by(outcomes: list[Outcome]) -> dict[str, int]:
    return dict(
        Counter(
            f"{o.usage.provider}:{o.usage.model}"
            for o in outcomes
            if o.status == "ok" and o.usage.model
        ).most_common()
    )


async def _config(store: RedisBudget) -> ClassifierConfig:
    """설정 파일에 관리자 페이지(local 모드)에서 고른 값을 합친다. 분석마다 새로 읽는다."""
    return ai_settings.apply(await RedisStore(store.redis).load())


async def _fetch_with_progress(adapter, url: str, limit: int, events: asyncio.Queue) -> FetchResult:
    def on_progress(n: int) -> None:
        events.put_nowait(("progress", {"stage": "collect", "done": n, "total": limit}))

    return await adapter.fetch(url, limit=limit, on_progress=on_progress)


def _prepare_classifier(
    classifier: Classifier | None, cfg: ClassifierConfig, store: RedisBudget
) -> Classifier:
    try:
        if classifier is None:
            return factory.build_chain(cfg, store)
        if not isinstance(classifier, FallbackClassifier):
            # 직접 받은 분류기도 같은 예산 관문을 거치게 한다
            return FallbackClassifier([classifier], BudgetGate(cfg, store))
        return classifier
    except ClassifierError as e:
        raise AnalyzeError("CLASSIFIER_UNAVAILABLE", str(e)) from e


async def _classify_stream(
    normalized: str | None,
    platform: str,
    result: FetchResult,
    limit: int,
    classifier: Classifier,
    cfg: ClassifierConfig,
) -> AsyncIterator[Event]:
    """모은 항목을 분류해 meta → items·progress → done 을 보낸다."""
    raws = [c for c in result.comments if c.body.strip()]
    yield (
        "meta",
        {
            "url": normalized,
            "platform": platform,
            "kind": result.kind,
            "post": {
                "external_id": result.post.external_id,
                "url": result.post.url or None,
                "title": result.post.title,
                "posted_at": result.post.posted_at.isoformat() if result.post.posted_at else None,
            },
            "total": len(raws),
            "limit": limit,
            "limit_reached": result.limit_reached,
            "model": getattr(classifier, "label", f"{classifier.provider}:{classifier.model}"),
            "prompt_version": cfg.prompt_version,
        },
    )

    # ---- 분류 (배치마다 결과를 바로 보낸다) ----
    context = Context(platform=platform, text=result.post.context())
    size = cfg.classifier.batch_size
    all_outcomes: list[Outcome] = []
    stopped: str | None = None
    waits = RATE_LIMIT_WAITS
    if len(classifier.members) == 1:
        waits = (*waits, *SINGLE_EXTRA_WAITS)
    started = time.monotonic()
    for start in range(0, len(raws), size):
        chunk = raws[start : start + size]
        items = [Item(key=(start + i, 1), text=c.body) for i, c in enumerate(chunk)]
        outcomes: list[Outcome] = []
        for wait in (*waits, None):
            run = await classify_items(classifier, items, context, size)
            outcomes.extend(run.outcomes)
            judged = {o.key for o in run.outcomes}
            items = [i for i in items if i.key not in judged]  # 기다린 뒤에는 남은 것만 다시
            if run.stopped != "rate_limited" or wait is None:
                break
            if not classifier.retry_rate_limited():
                run.stopped = "error"
                break  # 인증 실패처럼 기다려도 풀리지 않는 경우
            yield ("progress", {"stage": "waiting", "seconds": wait, "reason": "rate_limited"})
            await asyncio.sleep(wait)
        by_idx = {o.key[0]: o for o in outcomes}
        all_outcomes.extend(outcomes)
        # 한도로 멈춰 손대지 못한 항목은 보내지 않는다 (멈춘 이유는 done.stopped 로 알림)
        sent = [
            _item_payload(c, by_idx[start + i]) for i, c in enumerate(chunk) if start + i in by_idx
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
            "models": judged_by(all_outcomes),  # 실제로 판정한 AI → 건수
            "seconds": round(time.monotonic() - started, 1),  # 판정에 걸린 시간 (기다린 시간 포함)
            "stopped": stopped,  # None | budget(일일 한도) | rate_limited | error
            "stop_detail": classifier.last_error if stopped == "error" else None,
            "analyzed_at": datetime.now(UTC).isoformat(),
        },
    )


async def analyze_stream(
    url: str,
    limit: int | None = None,
    store: RedisBudget | None = None,
    classifier: Classifier | None = None,
    cfg: ClassifierConfig | None = None,
) -> AsyncIterator[Event]:
    limit = min(limit or settings.MAX_ITEMS_PER_ANALYSIS, settings.MAX_ITEMS_PER_ANALYSIS)
    owns_store = store is None
    store = store or RedisBudget()
    try:
        cfg = cfg or await _config(store)
        try:
            adapter = registry.resolve(url.strip())
        except registry.UnsupportedSiteError as e:
            raise AnalyzeError("UNSUPPORTED_SITE", str(e), e.reason) from e
        if adapter.platform == "youtube" and not settings.YOUTUBE_API_KEY:
            raise AnalyzeError(
                "UNSUPPORTED_SITE",
                "유튜브는 API 키가 있어야 링크로 분석할 수 있습니다. (.env 의 YOUTUBE_API_KEY)",
                "api_key",
            )
        normalized = adapter.normalize_url(url.strip())
        # 수집 전에 분류기를 준비한다 (키가 없으면 YouTube 쿼터를 쓰기 전에 실패)
        classifier = _prepare_classifier(classifier, cfg, store)

        # ---- 수집 ----
        if adapter.platform == "youtube":
            used = await store.get(budget.YOUTUBE_UNITS)
            if used + YOUTUBE_RESERVE_UNITS > settings.YOUTUBE_DAILY_UNITS:
                raise AnalyzeError(
                    "QUOTA",
                    "오늘 YouTube 쿼터를 거의 다 썼습니다. 내일 다시 시도하세요.",
                    "quota",
                )

        progress: asyncio.Queue = asyncio.Queue()
        task = asyncio.create_task(_fetch_with_progress(adapter, normalized, limit, progress))
        try:
            while not task.done():
                try:
                    yield await asyncio.wait_for(progress.get(), timeout=0.5)
                except TimeoutError:
                    continue
        finally:
            task.cancel()  # 취소하면 사이트 읽기도 멈춘다 (끝난 뒤라면 아무 일도 없다)
        while not progress.empty():
            yield progress.get_nowait()
        try:
            result = task.result()
            units = result.cost_units
        except QuotaExceededError as e:
            units = getattr(adapter, "last_units", 0)
            raise AnalyzeError("QUOTA", str(e), e.reason) from e
        except CollectorError as e:
            units = getattr(adapter, "last_units", 0)
            raise AnalyzeError("COLLECT_FAILED", str(e), e.reason) from e
        except httpx.HTTPError as e:
            units = getattr(adapter, "last_units", 0)
            raise AnalyzeError(
                "COLLECT_FAILED", f"사이트에 연결하지 못했습니다. ({type(e).__name__})", "network"
            ) from e
        finally:
            # 실패해도 이미 쓴 쿼터는 기록한다
            if adapter.platform == "youtube":
                await store.add(budget.YOUTUBE_UNITS, units)

        async for event in _classify_stream(
            normalized, adapter.platform, result, limit, classifier, cfg
        ):
            yield event
    except AnalyzeError as e:
        yield ("error", e.payload())
    except Exception:
        # 스트림이 말없이 끊기지 않게 오류 이벤트로 끝낸다 (자세한 내용은 서버 로그)
        log.exception("analyze.failed")
        yield ("error", {"code": "INTERNAL", "message": "분석 중 오류가 발생했습니다."})
    finally:
        if owns_store:
            await store.aclose()


async def analyze_pasted(
    url: str | None,
    title: str | None,
    items: list[CommentRaw],
    kind: ItemKind = "comment",
    store: RedisBudget | None = None,
    classifier: Classifier | None = None,
    cfg: ClassifierConfig | None = None,
) -> AsyncIterator[Event]:
    """복사해 붙여넣은 댓글이나 게시글 제목을 분류한다. 서버는 접속도 저장도 하지 않는다.

    링크는 나중에 원래 글을 찾아갈 때 쓰는 것이라 없어도 된다 (platform 은 manual).
    """
    limit = settings.MAX_ITEMS_PER_ANALYSIS
    owns_store = store is None
    store = store or RedisBudget()
    try:
        cfg = cfg or await _config(store)
        try:
            normalized = normalize_url(url) if url else None
        except ValueError as e:
            raise AnalyzeError("INVALID_LINK", str(e)) from e
        if len(items) > limit:
            raise AnalyzeError(
                "TOO_MANY", f"한 번에 {limit:,}건까지 분석합니다. 나눠서 붙여넣어 주세요."
            )
        for c in items:
            c.url = c.url or normalized
        result = FetchResult(
            post=PostRaw("pasted", normalized or "", (title or "").strip() or None),
            comments=items,
            complete=False,
            kind=kind,
        )
        classifier = _prepare_classifier(classifier, cfg, store)
        platform = registry.platform_of(normalized) if normalized else "manual"
        async for event in _classify_stream(normalized, platform, result, limit, classifier, cfg):
            yield event
    except AnalyzeError as e:
        yield ("error", e.payload())
    except Exception:
        # 스트림이 말없이 끊기지 않게 오류 이벤트로 끝낸다 (자세한 내용은 서버 로그)
        log.exception("analyze.failed")
        yield ("error", {"code": "INTERNAL", "message": "분석 중 오류가 발생했습니다."})
    finally:
        if owns_store:
            await store.aclose()
