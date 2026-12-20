"""관리자 설정을 두는 곳. db 모드는 PostgreSQL, local 모드는 Redis (DB 를 쓰지 않으므로).

로그인 실패 횟수도 같은 곳에 센다. 키는 암호화된 값만 들어온다 (ai_settings 가 감싼다).
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSetting, AuditLog

ROW = "ai"
FAILED = "admin.login_failed"
_LOCK_ID = 740_005  # 동시에 여러 번 시도해도 횟수를 정확히 세기 위한 잠금 번호

Change = Callable[[dict[str, Any]], None]


class AdminStore(Protocol):
    async def load(self) -> dict[str, Any]: ...

    async def edit(self, action: str, detail: dict[str, Any], change: Change) -> None: ...

    async def try_login(self, ip: str, ok: bool, limit: int, minutes: int) -> bool:
        """시도를 기록한다. 이미 limit 번 틀렸으면 False (맞는 암호여도 막는다)."""
        ...


class DbStore:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def load(self) -> dict[str, Any]:
        row = await self.session.execute(select(AppSetting.value).where(AppSetting.key == ROW))
        return row.scalar_one_or_none() or {}

    async def edit(self, action: str, detail: dict[str, Any], change: Change) -> None:
        """한 번에 한 사람만 고치도록 줄을 잠그고 바꾼 뒤 감사 로그를 남긴다 (키 값은 안 남긴다)."""
        s = self.session
        await s.execute(
            insert(AppSetting)
            .values(key=ROW, value={})
            .on_conflict_do_nothing(index_elements=["key"])
        )
        row = (
            await s.execute(
                select(AppSetting).where(AppSetting.key == ROW).with_for_update(),
                execution_options={"populate_existing": True},
            )
        ).scalar_one()
        value = dict(row.value)
        change(value)
        row.value = value
        s.add(AuditLog(action=action, target="ai", detail=detail))
        await s.commit()

    async def try_login(self, ip: str, ok: bool, limit: int, minutes: int) -> bool:
        s = self.session
        await s.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_ID})
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        fails = (
            await s.execute(
                select(func.count()).where(
                    AuditLog.action == FAILED, AuditLog.target == f"ip:{ip}", AuditLog.at > since
                )
            )
        ).scalar_one()
        if fails >= limit:
            await s.rollback()
            return False
        s.add(AuditLog(action="admin.login" if ok else FAILED, target=f"ip:{ip}"))
        await s.commit()
        return True


class RedisStore:
    KEY = "admin:ai"

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def load(self) -> dict[str, Any]:
        raw = await self.redis.get(self.KEY)
        return json.loads(raw) if raw else {}

    async def edit(self, action: str, detail: dict[str, Any], change: Change) -> None:
        async with self.redis.lock(f"{self.KEY}:lock", timeout=5):
            value = await self.load()
            change(value)
            await self.redis.set(self.KEY, json.dumps(value, ensure_ascii=False))

    async def try_login(self, ip: str, ok: bool, limit: int, minutes: int) -> bool:
        key = f"admin:fails:{ip}"
        tries = await self.redis.incr(key)  # 먼저 세어 동시에 여러 번 시도해도 넘지 못하게 한다
        if tries == 1:
            await self.redis.expire(key, minutes * 60)
        if tries > limit:
            return False
        if ok:
            await self.redis.delete(key)
        return True
