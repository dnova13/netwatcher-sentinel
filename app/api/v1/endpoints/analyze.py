"""local 모드 분석 API: 링크 1개를 수집·분류해 SSE 로 보낸다. 서버는 저장하지 않는다."""

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.analyze import analyze_stream

router = APIRouter()


class AnalyzeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    limit: int | None = Field(
        None, ge=1, le=10_000
    )  # 서버 상한(MAX_ITEMS_PER_ANALYSIS)을 넘지 못함


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def stream(req: AnalyzeRequest) -> StreamingResponse:
    """이벤트: meta, progress, items, done, error (설계서 v3 11장)."""

    async def gen() -> AsyncIterator[str]:
        async for event, data in analyze_stream(req.url, req.limit):
            yield sse(event, data)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # 프록시(nginx) 버퍼링 끄기
            "X-Max-Items": str(settings.MAX_ITEMS_PER_ANALYSIS),
        },
    )
