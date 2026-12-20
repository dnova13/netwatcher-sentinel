"""사람 검토와 정답 라벨 스키마."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from classifiers.base import Emotion, LegalFlag, Polarity


class Label(BaseModel):
    """사람이 붙이는 판정. 모델 판정(Result)과 같은 규칙으로 맞춘다."""

    polarity: Polarity
    primary: Emotion | None = None
    emotions: list[Emotion] = []
    intensity: int = Field(2, ge=1, le=3)
    legal_flag: LegalFlag | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "Label":
        if self.polarity == "중립":
            self.primary, self.emotions = None, []
        elif self.primary and self.primary not in self.emotions:
            self.emotions = [self.primary, *self.emotions]
        return self


class Vote(BaseModel):
    model: str
    mode: str  # single | parallel | reverify
    status: str
    polarity: str | None
    primary: str | None
    intensity: int | None
    legal_flag: str | None
    legal_reason: str | None
    confidence: float | None


class ReviewItem(BaseModel):
    id: int
    reason: str
    body: str
    platform: str
    url: str | None
    post_title: str | None
    created_at: datetime
    current: Label
    votes: list[Vote]


class ReviewPage(BaseModel):
    total: int
    items: list[ReviewItem]
