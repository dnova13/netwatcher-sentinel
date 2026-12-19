"""조회용 스키마. 작성자 정보는 법적 검토(LegalFlaggedRead)에서만 반환한다."""

from datetime import date, datetime

from pydantic import BaseModel


class Classification(BaseModel):
    polarity: str
    primary_emotion: str | None
    emotions: list[str]
    intensity: int
    legal_flag: str | None
    confidence: float | None
    method: str


class CommentRead(BaseModel):
    id: int
    kind: str  # comment | post(게시판 글)
    url: str | None
    external_id: str
    parent_external_id: str | None
    body: str | None
    version: int
    posted_at: datetime | None
    deleted_at: datetime | None
    classification: Classification | None


class PostRead(BaseModel):
    id: int
    target_id: int
    target_kind: str  # post(댓글 분석) | board(게시판 글 분석)
    platform: str
    url: str
    title: str | None
    posted_at: datetime | None
    last_seen_at: datetime | None
    comment_count: int
    classified_count: int
    polarity: dict[str, int]


class DailyCount(BaseModel):
    day: date
    긍정: int = 0
    부정: int = 0
    중립: int = 0


class SentimentStats(BaseModel):
    total: int
    polarity: dict[str, int]
    emotions: dict[str, int]
    intensity: dict[str, int]
    legal_flags: dict[str, int]
    daily: list[DailyCount]


class LegalFlaggedRead(BaseModel):
    """법적 검토 (고소 당할 수 있는 심한 댓글·글)."""

    id: int
    kind: str
    url: str | None
    external_id: str
    body: str | None
    posted_at: datetime | None
    first_seen_at: datetime
    deleted_at: datetime | None
    post_id: int
    target_id: int
    post_url: str
    post_title: str | None
    platform: str
    legal_flag: str
    legal_reason: str | None
    confidence: float | None
    decided_at: datetime
    author_display: str | None
    author_platform_id: str | None
    # 5단계: 법적 검토로 복사된 경우 (작성자·본문은 후보에 영구 보관된 값을 우선한다)
    candidate_id: int | None = None
    review_status: str | None = None
    evidence_status: str | None = None
    evidence_error: str | None = None
    evidence_count: int = 0
