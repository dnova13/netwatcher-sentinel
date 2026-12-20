"""local 모드 분석 API: 링크 또는 붙여넣은 댓글을 뒤에서 분류한다.

결과는 브라우저가 받아 갈 때까지만 메모리에 둔다 (app/services/analyze_jobs.py).
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import ClientIp
from app.services.analyze import analyze_pasted, analyze_stream
from app.services.analyze_jobs import jobs
from collectors.base import CommentRaw

router = APIRouter()


class AnalyzeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    limit: int | None = Field(
        None, ge=1, le=10_000
    )  # 서버 상한(MAX_ITEMS_PER_ANALYSIS)을 넘지 못함


class PastedItem(BaseModel):
    id: str = Field(min_length=1, max_length=64)  # 브라우저가 만든 값. 중복 확인에 쓴다
    body: str = Field(min_length=1, max_length=10_000)
    author: str | None = Field(None, max_length=200)
    posted_at: datetime | None = None
    url: str | None = Field(None, max_length=2000, pattern=r"^https?://")  # 게시글이면 그 글의 주소


class PasteRequest(BaseModel):
    url: str | None = Field(None, min_length=8, max_length=2000)  # 원래 글을 찾아갈 링크 (선택)
    title: str | None = Field(None, max_length=300)
    kind: Literal["comment", "post"] = "comment"  # post: 게시글 목록에서 복사한 글 제목
    items: list[PastedItem] = Field(min_length=1, max_length=10_000)


class JobCreated(BaseModel):
    job_id: str


class JobState(BaseModel):
    events: list[dict[str, Any]]  # {event: meta | items | done | error, data}
    next: int  # 다음에 물을 때 after 로 보낸다
    progress: dict[str, Any] | None
    finished: bool


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def start_link(req: AnalyzeRequest, ip: ClientIp) -> JobCreated:
    """링크 분석을 뒤에서 시작한다. 같은 IP 에서 돌고 있으면 409."""
    return JobCreated(job_id=jobs.start(analyze_stream(req.url, req.limit), ip))


@router.post("/jobs/paste", status_code=status.HTTP_202_ACCEPTED)
async def start_paste(req: PasteRequest, ip: ClientIp) -> JobCreated:
    """복사해 붙여넣은 댓글·게시글 분석을 뒤에서 시작한다. 서버는 링크에 접속하지 않는다."""
    items = [
        CommentRaw(
            i.id, i.body, author_display=i.author, posted_at=i.posted_at, kind=req.kind, url=i.url
        )
        for i in req.items
    ]
    return JobCreated(job_id=jobs.start(analyze_pasted(req.url, req.title, items, req.kind), ip))


@router.get("/jobs/{job_id}")
async def read_job(
    job_id: str, response: Response, after: Annotated[int, Query(ge=0)] = 0
) -> JobState:
    """진행 상황과 after 번째부터의 결과. 작업이 없으면 404 (받아 갔거나, 서버가 다시 켜졌거나)."""
    response.headers["Cache-Control"] = "no-store"
    return JobState(**jobs.read(job_id, after))


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_job(job_id: str) -> None:
    """결과를 저장한 브라우저가 부른다. 돌고 있는 작업이면 취소한다."""
    jobs.remove(job_id)
