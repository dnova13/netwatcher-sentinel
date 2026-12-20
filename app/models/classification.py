"""모델별 판정 이력(덮어쓰지 않음), 최종 판정, 검토 큐."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    REAL,
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ClassificationRun(Base):
    __tablename__ = "classification_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["comment_id", "version"],
            ["comment_versions.comment_id", "comment_versions.version"],
        ),
        Index("ix_classification_runs_comment_version", "comment_id", "version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    comment_id: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    model_version: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)  # single | parallel | reverify
    batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(Text)  # ok | blocked | error
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ClassificationFinal(Base):
    __tablename__ = "classification_final"
    __table_args__ = (
        ForeignKeyConstraint(
            ["comment_id", "version"],
            ["comment_versions.comment_id", "comment_versions.version"],
        ),
        Index("ix_classification_final_polarity_decided_at", "polarity", "decided_at"),
    )

    comment_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    polarity: Mapped[str] = mapped_column(Text)
    primary_emotion: Mapped[str | None] = mapped_column(Text)
    emotions: Mapped[list[str]] = mapped_column(ARRAY(Text))
    intensity: Mapped[int] = mapped_column(SmallInteger)
    legal_flag: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(REAL)
    agreement: Mapped[str | None] = mapped_column(Text)  # full | soft | hard | NULL(single)
    method: Mapped[str] = mapped_column(Text)  # single | majority | human
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewQueue(Base):
    __tablename__ = "review_queue"
    __table_args__ = (Index("ix_review_queue_comment_id", "comment_id", "version"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    comment_id: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)  # hard_disagree | tie | low_conf | legal | low_votes
    status: Mapped[str] = mapped_column(Text, default="open", server_default="open", index=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
