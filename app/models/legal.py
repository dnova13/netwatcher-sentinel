"""트랙 B: 사건, 법적 검토 대상, 증거 파일 (설계서 9장, 5단계)."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LegalCandidate(Base):
    """작성자 원본 표기와 본문 스냅샷은 여기에만 보관한다 (원문이 지워져도 유지).

    status(사람 검토): new → reviewing → confirmed | dismissed, confirmed → filed
    evidence_status(자동 캡처): pending → capturing → done | partial | failed | skipped
    """

    __tablename__ = "legal_candidates"
    __table_args__ = (UniqueConstraint("comment_id", "version"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    target_id: Mapped[int | None] = mapped_column(ForeignKey("watch_targets.id"))
    comment_id: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text, default="comment", server_default="comment")
    platform: Mapped[str | None] = mapped_column(Text)
    post_title: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    judged_by: Mapped[str | None] = mapped_column(Text)  # 판정 모델 (재검증했으면 그 모델)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"))
    flag: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    body_snapshot: Mapped[str] = mapped_column(Text)
    body_hash: Mapped[str] = mapped_column(Text)
    author_display: Mapped[str | None] = mapped_column(Text)
    author_platform_id: Mapped[str | None] = mapped_column(Text)
    post_url: Mapped[str | None] = mapped_column(Text)
    comment_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="new", server_default="new", index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(
        Text, default="pending", server_default="pending", index=True
    )
    evidence_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now()
    )


class EvidenceFile(Base):
    __tablename__ = "evidence_files"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    legal_candidate_id: Mapped[int] = mapped_column(ForeignKey("legal_candidates.id"))
    # screenshot_full | screenshot_item | html | mhtml | manifest | manual_upload
    kind: Mapped[str] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    content_type: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)
    # RFC 3161 시점 증명: granted | failed | disabled
    tsa_token: Mapped[bytes | None] = mapped_column(LargeBinary)
    tsa_status: Mapped[str | None] = mapped_column(Text)
    tsa_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
