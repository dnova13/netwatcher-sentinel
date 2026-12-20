"""수집 출처, 범용 추출기 규칙, 감시 대상."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Interval,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Source(Base):
    """플랫폼(어댑터) 단위 출처. 예: youtube, naver, dc, generic:<domain>."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, unique=True)
    adapter: Mapped[str] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    mode_override: Mapped[str | None] = mapped_column(Text)  # NULL | single | parallel


class SiteProfile(Base):
    """처음 보는 사이트에서 찾은 댓글 위치 규칙. 사용자마다 따로 둔다.

    status: analyzing → draft(사람 확인 대기) → verified | rejected, 분석 실패는 failed,
    쓰다가 구조가 바뀌면 broken
    """

    __tablename__ = "site_profiles"
    __table_args__ = (UniqueConstraint("owner_id", "domain", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    domain: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)  # 분석에 쓴 링크
    extractor: Mapped[str] = mapped_column(Text)  # dom | llm
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(Text, default="draft", server_default="draft")
    # 사람에게 보여줄 후보와 미리보기. 남의 글이 들어 있으므로 확인이 끝나면 지운다
    candidates: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    empty_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fail_reason: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WatchTarget(Base):
    """감시 대상: 댓글을 볼 링크(post) 또는 글 목록을 볼 게시판(board).

    v3: 사용자별 완전 분리. 같은 링크라도 사용자마다 따로 등록·수집한다.
    """

    __tablename__ = "watch_targets"
    __table_args__ = (
        UniqueConstraint("owner_id", "normalized_url"),
        Index(
            "ix_watch_targets_next_poll_at_active",
            "next_poll_at",
            postgresql_where=text("active"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    kind: Mapped[str] = mapped_column(Text, default="post", server_default="post")
    url: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str] = mapped_column(Text)
    poll_interval: Mapped[timedelta] = mapped_column(
        Interval, default=timedelta(minutes=10), server_default=text("'10 minutes'")
    )
    next_poll_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnalysisRun(Base):
    """수집·분석 1회 기록 (v3)."""

    __tablename__ = "analysis_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    target_id: Mapped[int] = mapped_column(
        ForeignKey("watch_targets.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="running")  # running | ok | error | skipped
    item_count: Mapped[int | None] = mapped_column(Integer)
    new_count: Mapped[int | None] = mapped_column(Integer)
    changed_count: Mapped[int | None] = mapped_column(Integer)
    deleted_count: Mapped[int | None] = mapped_column(Integer)
    limit_reached: Mapped[bool | None] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
