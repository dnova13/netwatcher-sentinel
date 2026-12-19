"""local 모드용 일일 한도 카운터 (Redis).

local 모드는 PostgreSQL 을 쓰지 않으므로 무료 API 호출 수·YouTube 쿼터를 Redis 에 센다.
사용자 데이터는 담지 않는다. 날짜 기준은 budget.day_for 와 같다 (YouTube 는 태평양 시간).
"""

from redis.asyncio import Redis

from app.core.config import settings
from app.services.budget import day_for

TTL_SECONDS = 3 * 24 * 3600

# 한도 안이면 더하고 새 값, 넘으면 -1 (여러 요청이 동시에 와도 한도를 넘지 않게 한 번에 처리)
_CONSUME = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local amt = tonumber(ARGV[1])
if cur + amt > tonumber(ARGV[2]) then return -1 end
local v = redis.call('INCRBYFLOAT', KEYS[1], amt)
redis.call('EXPIRE', KEYS[1], ARGV[3])
return v
"""


class RedisBudget:
    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis or Redis.from_url(settings.REDIS_URL)

    @staticmethod
    def _key(key: str) -> str:
        return f"budget:{day_for(key).isoformat()}:{key}"

    async def get(self, key: str) -> float:
        v = await self.redis.get(self._key(key))
        return float(v) if v is not None else 0.0

    async def add(self, key: str, amount: float) -> None:
        k = self._key(key)
        await self.redis.incrbyfloat(k, amount)
        await self.redis.expire(k, TTL_SECONDS)

    async def try_consume(self, key: str, limit: float, amount: float = 1) -> bool:
        res = await self.redis.eval(_CONSUME, 1, self._key(key), amount, limit, TTL_SECONDS)
        return float(res) >= 0

    async def aclose(self) -> None:
        await self.redis.aclose()
