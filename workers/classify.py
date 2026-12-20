"""분류 작업: 게시글 1개의 미분류 댓글을 배치로 분류해 저장한다."""

import time

from app.db.session import AsyncSessionLocal
from app.services import budget
from app.services.ai_settings import effective_config
from app.services.classification import pending_items, post_context, save_outcomes
from app.services.consensus import mode_for, run_consensus
from app.services.legal import create_candidates, reverify_flagged
from classifiers import factory
from classifiers.base import RateLimitedError
from classifiers.batch import classify_items
from classifiers.chain import BudgetGate, FallbackClassifier
from workers import queues
from workers.runtime import log, run_async

MAX_CONSENSUS_ROUNDS = 5
# 느린 모델(로컬 8B 는 1건에 약 5초)도 작업 제한 시간(queues: 20분) 전에 스스로 끝내고 저장한다.
# 남은 건은 스케줄러가 다시 넣는다
BATCHES_PER_ROUND = 2
TIME_LIMIT_SECONDS = 360


async def _classify(post_id: int) -> dict:
    totals = {"ok": 0, "blocked": 0, "error": 0, "review": 0}

    async with AsyncSessionLocal() as session:
        cfg = await effective_config(session)
        # single 모델 → fallback_chain 순서. 예산(호출 횟수·유료 비용)은 체인이 확인한다
        classifier = factory.build_chain(cfg, budget.DbCounters(session))
        context = await post_context(session, post_id)

        started = time.monotonic()
        while time.monotonic() - started < TIME_LIMIT_SECONDS:
            items = await pending_items(
                session, post_id, cfg.classifier.batch_size * BATCHES_PER_ROUND
            )
            if not items:
                break
            run = await classify_items(classifier, items, context, cfg.classifier.batch_size)
            # 중간에 멈췄더라도 끝난 결과는 먼저 저장한다
            counts = await save_outcomes(
                session, run.outcomes, classifier.provider, classifier.model, cfg.prompt_version
            )
            await session.commit()
            for k, v in counts.items():
                totals[k] += v
            if run.stopped == "budget":
                log.warning("classify.budget", post_id=post_id, provider=classifier.provider)
                break  # 남은 건은 다음 실행(스케줄러)에서 다시 대상이 된다
            if run.stopped == "rate_limited":
                # RQ 가 10초/60초/300초 간격으로 재시도한다 (저장된 건은 다시 분류하지 않음)
                raise RateLimitedError(f"{classifier.provider} 한도 초과로 중단")
            if counts["ok"] == 0:
                break  # 진전이 없으면 무한 반복하지 않는다

        # 애매한 건만 다른 모델에도 물어 합의를 낸다 (설계서 8장)
        models = factory.build_parallel(cfg)
        if models:
            everything = await mode_for(session, post_id, cfg) == "parallel"
            gate = BudgetGate(cfg, budget.DbCounters(session))
            for _ in range(MAX_CONSENSUS_ROUNDS):
                if time.monotonic() - started > TIME_LIMIT_SECONDS:
                    break
                agreed = await run_consensus(
                    session, post_id, cfg, models, gate, context, everything
                )
                if not any(agreed.values()):
                    break  # 대상이 없거나, 한도·장애로 아무 모델도 답하지 못함
                log.info("classify.consensus", post_id=post_id, **agreed)

        # 법적 플래그 → (재검증) → 법적 검토 → 증거 확보 작업 (설계서 9.1)
        reverifier = factory.build_reverify(cfg)
        if reverifier is not None:
            gate = BudgetGate(cfg, budget.DbCounters(session))
            rv = await reverify_flagged(
                session, post_id, FallbackClassifier([reverifier], gate), context,
                cfg.prompt_version,
            )  # fmt: skip
            await session.commit()
            if any(rv.values()):
                log.info("classify.reverify", post_id=post_id, **rv)
        created = await create_candidates(session, post_id)
        await session.commit()
        for cid in created:
            queues.try_enqueue_evidence(cid)
        totals["candidates"] = len(created)

    log.info("classify.done", post_id=post_id, model=classifier.model, **totals)
    return totals


def classify_post(post_id: int) -> dict:
    return run_async(lambda: _classify(post_id))
