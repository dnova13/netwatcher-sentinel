"""5단계 증거 파이프라인: 고소 후보 소유자·증거 상태, 증거 파일 메타데이터, 감사 로그 상세

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0002 까지는 legal_candidates 를 채우는 코드가 없었으므로 비어 있다 (NOT NULL 추가 가능)
    op.add_column("legal_candidates", sa.Column("owner_id", sa.Integer(), nullable=False))
    op.create_foreign_key(None, "legal_candidates", "users", ["owner_id"], ["id"])
    op.create_index(op.f("ix_legal_candidates_owner_id"), "legal_candidates", ["owner_id"])
    op.add_column("legal_candidates", sa.Column("target_id", sa.Integer(), nullable=True))
    op.create_foreign_key(None, "legal_candidates", "watch_targets", ["target_id"], ["id"])
    op.add_column(
        "legal_candidates",
        sa.Column("kind", sa.Text(), server_default="comment", nullable=False),
    )
    for name in ("platform", "post_title", "judged_by", "evidence_error"):
        op.add_column("legal_candidates", sa.Column(name, sa.Text(), nullable=True))
    for name in ("posted_at", "collected_at", "updated_at"):
        op.add_column("legal_candidates", sa.Column(name, sa.DateTime(timezone=True)))
    op.add_column(
        "legal_candidates",
        sa.Column("evidence_status", sa.Text(), server_default="pending", nullable=False),
    )
    op.create_index(
        op.f("ix_legal_candidates_evidence_status"), "legal_candidates", ["evidence_status"]
    )
    op.create_unique_constraint(
        "uq_legal_candidates_comment_id", "legal_candidates", ["comment_id", "version"]
    )

    op.add_column("evidence_files", sa.Column("size_bytes", sa.BigInteger()))
    for name in ("content_type", "filename", "tsa_status", "note"):
        op.add_column("evidence_files", sa.Column(name, sa.Text()))
    op.add_column("evidence_files", sa.Column("tsa_time", sa.DateTime(timezone=True)))
    op.add_column("evidence_files", sa.Column("uploaded_by", sa.Integer()))
    op.create_foreign_key(None, "evidence_files", "users", ["uploaded_by"], ["id"])
    op.add_column(
        "evidence_files",
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("audit_log", sa.Column("detail", postgresql.JSONB()))


def downgrade() -> None:
    op.drop_column("audit_log", "detail")
    for name in (
        "created_at", "uploaded_by", "tsa_time", "note", "tsa_status",
        "filename", "content_type", "size_bytes",
    ):  # fmt: skip
        op.drop_column("evidence_files", name)
    op.drop_constraint("uq_legal_candidates_comment_id", "legal_candidates", type_="unique")
    op.drop_index(op.f("ix_legal_candidates_evidence_status"), table_name="legal_candidates")
    op.drop_index(op.f("ix_legal_candidates_owner_id"), table_name="legal_candidates")
    for name in (
        "evidence_status", "updated_at", "collected_at", "posted_at", "evidence_error",
        "judged_by", "post_title", "platform", "kind", "target_id", "owner_id",
    ):  # fmt: skip
        op.drop_column("legal_candidates", name)
