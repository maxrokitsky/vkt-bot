"""add threads table.

Revision ID: f5b2c3d4e5a6
Revises: e4a1b2c3d4f5
Create Date: 2026-12-26 19:40:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f5b2c3d4e5a6"
down_revision: Union[str, None] = "e4a1b2c3d4f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "threads",
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("parent_chat_id", sa.String(), nullable=False),
        sa.Column("root_msg_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("thread_id"),
        sa.UniqueConstraint(
            "parent_chat_id", "root_msg_id", name="uq_threads_parent_msg"
        ),
    )
    op.create_index("ix_threads_parent_chat_id", "threads", ["parent_chat_id"])


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index("ix_threads_parent_chat_id", table_name="threads")
    op.drop_table("threads")
