"""Add reliability, retry, idempotency, and external tracking fields to posts.

Revision ID: 0003_post_reliability_fields
Revises: 0002_social_account_constraints
Create Date: 2026-12-25 00:02:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_post_reliability_fields"
down_revision: Union[str, Sequence[str], None] = "0002_social_account_constraints"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("posts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("idempotency_key", sa.String(), nullable=True))
        batch_op.add_column(
            sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("max_retries", sa.Integer(), server_default="3", nullable=False)
        )
        batch_op.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("external_post_id", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("ig_container_id", sa.String(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_posts_user_idempotency_key",
            ["user_id", "idempotency_key"],
        )

    op.create_index(
        "idx_posts_dispatch_due",
        "posts",
        ["status", "scheduled_at", "next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_posts_dispatch_due", table_name="posts")

    with op.batch_alter_table("posts", schema=None) as batch_op:
        batch_op.drop_constraint("uq_posts_user_idempotency_key", type_="unique")
        batch_op.drop_column("ig_container_id")
        batch_op.drop_column("external_post_id")
        batch_op.drop_column("locked_at")
        batch_op.drop_column("next_retry_at")
        batch_op.drop_column("max_retries")
        batch_op.drop_column("retry_count")
        batch_op.drop_column("idempotency_key")
