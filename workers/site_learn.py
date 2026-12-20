"""사이트 분석 작업: 처음 보는 사이트의 댓글 위치를 찾아 사람 확인을 기다린다."""

from app.db.session import AsyncSessionLocal
from app.models import SiteProfile
from app.services import budget
from app.services.ai_settings import effective_config
from classifiers import factory
from classifiers.base import ClassifierError
from classifiers.chain import BudgetGate
from classifiers.config import ClassifierConfig
from classifiers.openai_compat import OpenAICompatClassifier
from collectors.base import CollectorError
from site_learner.learn import learn
from site_learner.llm import Ask
from workers.runtime import log, run_async


def _build_ask(session, cfg: ClassifierConfig) -> Ask | None:
    """모델에 물어보는 함수. 키가 없으면 None (반복 구조 분석만 한다)."""
    if not cfg.site_learning.model:
        return None
    try:
        model = factory.build(cfg.site_learning.model, cfg)
    except ClassifierError:
        return None
    if not isinstance(model, OpenAICompatClassifier):
        return None
    gate = BudgetGate(cfg, budget.DbCounters(session))

    async def ask(system: str, user: str) -> str:
        if not await gate.allow(model):
            return ""
        try:
            text, usage = await model.complete(system, user)
        except ClassifierError:
            return ""  # 모델이 안 되면 '못 찾음'으로 끝낸다
        await gate.charge(model, usage)
        return text

    return ask


async def _learn(profile_id: int) -> dict:
    async with AsyncSessionLocal() as session:
        p = await session.get(SiteProfile, profile_id)
        if p is None or p.status != "analyzing":
            return {"skipped": "status"}
        try:
            found = await learn(p.url, _build_ask(session, await effective_config(session)))
        except CollectorError as e:
            p.status, p.fail_reason = "failed", str(e)
            await session.commit()
            log.info("site_learn.failed", profile_id=profile_id, domain=p.domain)
            return {"error": str(e)}
        except Exception as e:
            p.status, p.fail_reason = "failed", f"분석 중 오류가 났습니다 ({type(e).__name__})."
            await session.commit()
            raise
        p.extractor, p.status = found.extractor, "draft"
        p.candidates = [
            {"rules": c.rules.model_dump(), "count": c.count, "score": c.score,
             "samples": c.samples}
            for c in found.candidates
        ]  # fmt: skip
        await session.commit()
        log.info("site_learn.done", profile_id=profile_id, domain=p.domain,
                 candidates=len(p.candidates))  # fmt: skip
        return {"candidates": len(p.candidates)}


def learn_site(profile_id: int) -> dict:
    return run_async(lambda: _learn(profile_id))
