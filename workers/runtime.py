"""RQ 작업(동기 함수)에서 async 코드를 실행하는 도우미."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

import structlog

from app.db.engine import engine

T = TypeVar("T")

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(ensure_ascii=False),
    ]
)
log = structlog.get_logger()


def run_async[T](fn: Callable[[], Awaitable[T]]) -> T:
    """작업마다 새 이벤트 루프를 쓰므로, 끝나면 커넥션 풀을 비워 다음 루프와 섞이지 않게 한다."""

    async def _main() -> T:
        try:
            return await fn()
        finally:
            await engine.dispose()

    return asyncio.run(_main())
