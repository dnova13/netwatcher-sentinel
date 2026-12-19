"""일일 예산·쿼터 카운터 (budget_counters).

YouTube 쿼터는 태평양 시간 자정에 초기화되므로 그 기준 날짜를 쓰고, 나머지는 UTC 날짜를 쓴다.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PACIFIC = ZoneInfo("America/Los_Angeles")
UTC = ZoneInfo("UTC")

YOUTUBE_UNITS = "youtube_units"


def calls_key(provider: str) -> str:
    return f"{provider}_calls"


def _tz(key: str) -> ZoneInfo:
    return PACIFIC if key.startswith("youtube") else UTC


def day_for(key: str, now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(_tz(key)).date()


def next_reset(key: str, now: datetime | None = None) -> datetime:
    """다음 초기화 시각(UTC)."""
    local = (now or datetime.now(UTC)).astimezone(_tz(key))
    midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), _tz(key))
    return midnight.astimezone(UTC) + timedelta(minutes=5)


async def get(session: AsyncSession, key: str) -> Decimal:
    row = await session.execute(
        text("SELECT value FROM budget_counters WHERE day = :d AND key = :k"),
        {"d": day_for(key), "k": key},
    )
    return row.scalar_one_or_none() or Decimal(0)


async def add(session: AsyncSession, key: str, amount: float | int) -> None:
    """무조건 더한다 (이미 쓴 쿼터 기록용)."""
    await session.execute(
        text(
            "INSERT INTO budget_counters (day, key, value) VALUES (:d, :k, :a) "
            "ON CONFLICT (day, key) DO UPDATE SET value = budget_counters.value + :a"
        ),
        {"d": day_for(key), "k": key, "a": amount},
    )


async def try_consume(session: AsyncSession, key: str, limit: float, amount: float = 1) -> bool:
    """한도 안이면 차감하고 True. 동시 실행되는 워커끼리도 한도를 넘지 않도록 한 문장으로 처리."""
    if amount > limit:
        return False
    row = await session.execute(
        text(
            "INSERT INTO budget_counters (day, key, value) VALUES (:d, :k, :a) "
            "ON CONFLICT (day, key) DO UPDATE SET value = budget_counters.value + :a "
            "WHERE budget_counters.value + :a <= :lim "
            "RETURNING value"
        ),
        {"d": day_for(key), "k": key, "a": amount, "lim": limit},
    )
    return row.scalar_one_or_none() is not None


class DbCounters:
    """분류기 예산 관문(classifiers.chain.CounterStore)용 DB 카운터.

    다른 워커가 바로 볼 수 있게 바뀔 때마다 즉시 커밋한다.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, key: str) -> float:
        return float(await get(self.session, key))

    async def add(self, key: str, amount: float) -> None:
        await add(self.session, key, amount)
        await self.session.commit()

    async def try_consume(self, key: str, limit: float, amount: float = 1) -> bool:
        ok = await try_consume(self.session, key, limit, amount)
        await self.session.commit()
        return ok
