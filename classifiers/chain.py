"""폴백 체인과 예산 관문 (설계서 7.4, 7.5).

- 체인의 첫 모델부터 시도하고, 한도 초과·일시 장애·설정 오류면 다음 모델로 넘어간다
- 한 번 실패한 모델은 이 체인 인스턴스(작업 1회) 안에서는 다시 부르지 않는다.
  한도 초과·일시 장애는 호출자가 기다린 뒤 retry_rate_limited() 로 되살릴 수 있다
- 예산 관문: 무료 공급자는 하루 호출 횟수, 유료 공급자는 하루 비용(달러)으로 막는다
"""

from collections.abc import Awaitable
from typing import Protocol

from classifiers.base import (
    CallResult,
    Classifier,
    ClassifierError,
    Context,
    RateLimitedError,
    TooLargeError,
    Usage,
)
from classifiers.batch import BudgetExhaustedError
from classifiers.config import ClassifierConfig

PAID_PROVIDERS = {"anthropic", "openai"}
PAID_USD = "paid_usd"


class CounterStore(Protocol):
    """DB(budget_counters)와 Redis 카운터가 같은 모양으로 맞춘 인터페이스."""

    def try_consume(self, key: str, limit: float, amount: float = 1) -> Awaitable[bool]: ...
    def get(self, key: str) -> Awaitable[float]: ...
    def add(self, key: str, amount: float) -> Awaitable[None]: ...


def cost_usd(cfg: ClassifierConfig, provider: str, model: str, usage: Usage) -> float | None:
    price = cfg.budget.pricing.get(f"{provider}:{model}")
    if price is None:
        return None
    return ((usage.input_tokens or 0) * price[0] + (usage.output_tokens or 0) * price[1]) / 1e6


class BudgetGate:
    def __init__(self, cfg: ClassifierConfig, store: CounterStore) -> None:
        self.cfg = cfg
        self.store = store

    async def allow(self, c: Classifier) -> bool:
        if c.provider in PAID_PROVIDERS:
            limit = self.cfg.budget.daily_paid_usd
            if limit <= 0 or f"{c.provider}:{c.model}" not in self.cfg.budget.pricing:
                return False  # 비용을 계산할 수 없으면 쓰지 않는다
            return float(await self.store.get(PAID_USD)) < limit
        limit = self.cfg.budget.daily_calls.get(c.provider)
        if limit is None:
            return True
        return await self.store.try_consume(f"{c.provider}_calls", limit)

    async def charge(self, c: Classifier, usage: Usage) -> None:
        if c.provider in PAID_PROVIDERS:
            cost = cost_usd(self.cfg, c.provider, c.model, usage)
            if cost:
                usage.cost_usd = round(cost, 6)
                await self.store.add(PAID_USD, usage.cost_usd)


class FallbackClassifier:
    """여러 분류기를 하나처럼 쓴다. provider·model 은 첫 모델 기준 (기록은 Usage 의 실제 값)."""

    def __init__(self, members: list[Classifier], gate: BudgetGate | None = None) -> None:
        if not members:
            raise ClassifierError("사용할 수 있는 분류 모델이 없습니다 (API 키를 확인하세요).")
        self.members = members
        self.gate = gate
        self.provider = members[0].provider
        self.model = members[0].model
        # 이 작업에서 다시 부르지 않을 모델과 이유: budget | rate_limited | error
        self._dead: dict[int, str] = {}
        self.last_error: str | None = None

    @property
    def label(self) -> str:
        return " → ".join(f"{m.provider}:{m.model}" for m in self.members)

    def retry_rate_limited(self) -> bool:
        """한도 초과·일시 장애로 뺀 모델을 다시 쓴다. 되살린 모델이 없으면 False."""
        revived = [i for i, why in self._dead.items() if why == "rate_limited"]
        for i in revived:
            del self._dead[i]
        return bool(revived)

    async def classify_batch(self, items: list[str], context: Context) -> CallResult:
        too_large: TooLargeError | None = None
        for i, c in enumerate(self.members):
            if i in self._dead:
                continue
            if self.gate is not None and not await self.gate.allow(c):
                self._dead[i] = "budget"
                continue
            try:
                res = await c.classify_batch(items, context)
            except RateLimitedError as e:
                self.last_error = str(e)
                self._dead[i] = "rate_limited"
                continue
            except TooLargeError as e:
                too_large = e  # 이 묶음만 다음 모델로 넘긴다. 다음 묶음은 다시 이 모델부터
                continue
            except ClassifierError as e:
                self.last_error = str(e)
                self._dead[i] = "error"
                continue
            res.usage.provider, res.usage.model = c.provider, c.model
            if self.gate is not None:
                await self.gate.charge(c, res.usage)
            return res
        if too_large:
            raise too_large
        if all(why == "budget" for why in self._dead.values()):
            raise BudgetExhaustedError("모든 분류 모델의 오늘 한도를 다 썼습니다.")
        raise RateLimitedError(self.last_error or "모든 분류 모델이 실패했습니다.")
