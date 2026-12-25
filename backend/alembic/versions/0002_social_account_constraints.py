"""Deduplicate social_accounts and add unique/cascade constraints.

Revision ID: 0002_social_account_constraints
Revises: 0001_baseline
Create Date: 2026-12-25 00:01:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_social_account_constraints"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Remove any orphan rows with NULL user_id before enforcing NOT NULL
    op.execute(sa.text("DELETE FROM social_accounts WHERE user_id IS NULL"))

    # Portable deduplication: keep the latest row (highest id) per (user_id, platform)
    op.execute(
        sa.text(
            """
            DELETE FROM social_accounts
            WHERE id NOT IN (
                SELECT max_id FROM (
                    SELECT MAX(id) AS max_id
                    FROM social_accounts
                    GROUP BY user_id, platform
                ) AS keep_rows
            )
            """
        )
    )

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_fks = [
        fk["name"]
        for fk in inspector.get_foreign_keys("social_accounts")
        if fk.get("constrained_columns") == ["user_id"] and fk.get("name")
    ]

    with op.batch_alter_table("social_accounts", schema=None) as batch_op:
        for fk_name in existing_fks:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_social_accounts_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.alter_column("user_id", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column(
            "expires_at",
            existing_type=sa.DateTime(),
            type_=sa.DateTime(timezone=True),
            existing_nullable=True,
        )
        batch_op.create_unique_constraint(
            "uq_social_accounts_user_platform",
            ["user_id", "platform"],
        )


def downgrade() -> None:
    with op.batch_alter_table("social_accounts", schema=None) as batch_op:
        batch_op.drop_constraint("uq_social_accounts_user_platform", type_="unique")
        batch_op.alter_column(
            "expires_at",
            existing_type=sa.DateTime(timezone=True),
            type_=sa.DateTime(),
            existing_nullable=True,
        )
        batch_op.alter_column("user_id", existing_type=sa.Integer(), nullable=True)
        batch_op.drop_constraint("fk_social_accounts_user_id_users", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_social_accounts_user_id_users",
            "users",
            ["user_id"],
            ["id"],
        )
