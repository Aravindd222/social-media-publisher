"""Add needs_reconnect flag to social_accounts.

Revision ID: 0004_social_account_reconnect
Revises: 0003_post_reliability_fields
Create Date: 2026-12-25 00:03:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_social_account_reconnect"
down_revision: Union[str, Sequence[str], None] = "0003_post_reliability_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("social_accounts", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "needs_reconnect",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("social_accounts", schema=None) as batch_op:
        batch_op.drop_column("needs_reconnect")
