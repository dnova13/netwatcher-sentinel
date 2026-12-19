from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field


class TargetCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000, examples=["https://youtu.be/dQw4w9WgXcQ"])
    poll_minutes: int | None = Field(None, ge=5, le=24 * 60)


class TargetUpdate(BaseModel):
    active: bool | None = None
    poll_minutes: int | None = Field(None, ge=5, le=24 * 60)


class TargetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    url: str
    normalized_url: str
    adapter: str
    active: bool
    poll_interval: timedelta
    next_poll_at: datetime
    last_polled_at: datetime | None
    last_error: str | None
    created_at: datetime


class TargetCreated(TargetRead):
    collect_queued: bool
