"""모델 품질 (설계서 12장): 호출량·비용·실패율, 최종 판정과의 일치율, 오늘 남은 한도."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.quality import BudgetRow, ModelRow, QualityRead
from app.services import budget
from classifiers.chain import PAID_USD
from classifiers.config import ClassifierConfig


async def quality(session: AsyncSession, uid: int, days: int, cfg: ClassifierConfig) -> QualityRead:
    rows = await session.execute(
        text("""
        SELECT r.provider, r.model,
               count(DISTINCT r.batch_id) AS calls,
               count(*) AS items,
               count(*) FILTER (WHERE r.status = 'ok') AS ok,
               count(*) FILTER (WHERE r.status = 'blocked') AS blocked,
               count(*) FILTER (WHERE r.status = 'error') AS error,
               coalesce(sum(r.input_tokens), 0) AS input_tokens,
               coalesce(sum(r.output_tokens), 0) AS output_tokens,
               coalesce(sum(r.cost_usd), 0)::float AS cost_usd,
               avg(r.latency_ms)::float AS latency_ms,
               count(*) FILTER (WHERE r.status = 'ok' AND f.method = 'human') AS human_n,
               count(*) FILTER (WHERE r.status = 'ok' AND f.method = 'human'
                                AND r.result ->> 'polarity' = f.polarity) AS human_same,
               count(*) FILTER (WHERE r.status = 'ok' AND f.method = 'majority') AS vote_n,
               count(*) FILTER (WHERE r.status = 'ok' AND f.method = 'majority'
                                AND r.result ->> 'polarity' = f.polarity) AS vote_same
        FROM classification_runs r
        JOIN comments c ON c.id = r.comment_id
        JOIN posts p ON p.id = c.post_id
        JOIN watch_targets t ON t.id = p.target_id
        LEFT JOIN classification_final f ON f.comment_id = r.comment_id AND f.version = r.version
        WHERE t.owner_id = :uid AND r.created_at >= now() - make_interval(days => :days)
        GROUP BY 1, 2 ORDER BY items DESC
        """),
        {"uid": uid, "days": days},
    )
    models = [ModelRow.model_validate(dict(r._mapping)) for r in rows]
    agreement = await session.execute(
        text("""
        SELECT f.agreement, count(*) AS n FROM classification_final f
        JOIN comments c ON c.id = f.comment_id AND c.current_version = f.version
        JOIN posts p ON p.id = c.post_id
        JOIN watch_targets t ON t.id = p.target_id
        WHERE t.owner_id = :uid AND f.agreement IS NOT NULL
          AND f.decided_at >= now() - make_interval(days => :days)
        GROUP BY 1
        """),
        {"uid": uid, "days": days},
    )
    # 한도는 서버 전체가 같이 쓴다 (API 키가 하나이므로)
    budgets = [
        BudgetRow(
            key=p, used=float(await budget.get(session, budget.calls_key(p))), limit=n, unit="회"
        )
        for p, n in cfg.budget.daily_calls.items()
    ]
    budgets.append(
        BudgetRow(
            key="유료 모델", used=float(await budget.get(session, PAID_USD)),
            limit=cfg.budget.daily_paid_usd, unit="달러",
        )
    )  # fmt: skip
    return QualityRead(
        days=days, models=models, agreement={r.agreement: r.n for r in agreement}, budgets=budgets
    )
