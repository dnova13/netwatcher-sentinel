"""처음 보는 사이트 분석."""

from datetime import datetime

from pydantic import BaseModel, Field


class SiteAnalyze(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


class SiteSample(BaseModel):
    author: str | None
    posted_at: datetime | None
    body: str


class SiteCandidate(BaseModel):
    count: int
    samples: list[SiteSample]


class SiteProfileRead(BaseModel):
    id: int
    domain: str
    url: str
    status: str  # analyzing | draft | verified | rejected | failed | broken
    fail_reason: str | None
    candidates: list[SiteCandidate]
    created_at: datetime


class SiteVerify(BaseModel):
    # 맞는 후보의 순번. null 이면 "맞는 것이 없음"
    candidate: int | None = Field(None, ge=0, le=2)
