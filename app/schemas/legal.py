"""법적 검토 상세·검토·증거 파일 스키마 (db 모드, 설계서 9장)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ReviewStatus = Literal["new", "reviewing", "confirmed", "dismissed", "filed"]


class EvidenceFileRead(BaseModel):
    id: int
    kind: str
    sha256: str
    size_bytes: int | None
    content_type: str | None
    filename: str | None
    tsa_status: str | None
    tsa_time: datetime | None
    captured_at: datetime | None
    created_at: datetime
    uploaded_by: int | None
    note: str | None

    model_config = {"from_attributes": True}


class CandidateRead(BaseModel):
    id: int
    target_id: int | None
    comment_id: int
    kind: str
    platform: str | None
    flag: str
    reason: str | None
    judged_by: str | None
    body_snapshot: str
    body_hash: str
    author_display: str | None
    author_platform_id: str | None
    post_title: str | None
    post_url: str | None
    comment_url: str | None
    posted_at: datetime | None
    collected_at: datetime | None
    status: ReviewStatus
    reviewer_note: str | None
    evidence_status: str
    evidence_error: str | None
    created_at: datetime
    updated_at: datetime | None
    files: list[EvidenceFileRead] = []

    model_config = {"from_attributes": True}


class CandidateUpdate(BaseModel):
    status: ReviewStatus | None = None
    reviewer_note: str | None = Field(None, max_length=5000)


class FileLink(BaseModel):
    url: str
    expires_at: datetime
