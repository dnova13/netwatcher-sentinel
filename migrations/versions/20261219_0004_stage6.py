"""6단계: 사용자별 사이트 규칙, 정답 세트(골드셋)와 평가, 검토 처리 시각

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0003 까지는 site_profiles 를 채우는 코드가 없었으므로 비어 있다 (NOT NULL 추가 가능)
    op.add_column("site_profiles", sa.Column("owner_id", sa.Integer(), nullable=False))
    op.create_foreign_key(
        "fk_site_profiles_owner_id_users", "site_profiles", "users", ["owner_id"], ["id"]
    )
    op.add_column("site_profiles", sa.Column("url", sa.Text(), nullable=False))
    op.add_column("site_profiles", sa.Column("candidates", postgresql.JSONB()))
    op.add_column(
        "site_profiles", sa.Column("empty_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.drop_constraint("uq_site_profiles_domain", "site_profiles", type_="unique")
    op.create_unique_constraint(
        "uq_site_profiles_owner_id", "site_profiles", ["owner_id", "domain", "version"]
    )

    op.add_column("review_queue", sa.Column("resolved_at", sa.DateTime(timezone=True)))
    op.create_index("ix_review_queue_comment_id", "review_queue", ["comment_id", "version"])

    op.create_table(
        "gold_items",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_hash", sa.Text(), nullable=False),
        sa.Column("label", postgresql.JSONB()),
        sa.Column("labeled_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("owner_id", "body_hash", name="uq_gold_items_owner_id"),
    )
    op.create_table(
        "gold_evals",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("predictions", postgresql.JSONB()),
        sa.Column("metrics", postgresql.JSONB()),
        sa.Column("error", sa.Text()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_gold_evals_owner_id", "gold_evals", ["owner_id"])


def downgrade() -> None:
    op.drop_table("gold_evals")
    op.drop_table("gold_items")
    op.drop_index("ix_review_queue_comment_id", table_name="review_queue")
    op.drop_column("review_queue", "resolved_at")
    op.drop_constraint("uq_site_profiles_owner_id", "site_profiles", type_="unique")
    op.create_unique_constraint("uq_site_profiles_domain", "site_profiles", ["domain", "version"])
    for name in ("empty_count", "candidates", "url", "owner_id"):
        op.drop_column("site_profiles", name)
