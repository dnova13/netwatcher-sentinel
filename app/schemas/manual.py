"""직접 붙여넣기 입력 (설계서 9.5)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from classifiers.base import LegalFlag


class ManualItem(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)
    author: str | None = Field(None, max_length=200)
    posted_at: datetime | None = None
    kind: Literal["comment", "post"] = "comment"
    # 사용자가 직접 법적 검토로 보낼 때 고른 종류. 비우면 모델 판정에 맡긴다
    legal_flag: LegalFlag | None = None

    @field_validator("body")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("본문이 비어 있습니다.")
        return v.strip()

    @field_validator("author")
    @classmethod
    def _blank_author(cls, v: str | None) -> str | None:
        return (v or "").strip() or None


class ManualCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    title: str | None = Field(None, max_length=300)
    items: list[ManualItem] = Field(min_length=1, max_length=100)


class ManualResult(BaseModel):
    target_id: int
    post_id: int
    added: int
    duplicated: int
    candidate_ids: list[int]
    classify_queued: bool
