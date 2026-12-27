"""add agent_memories table.

Revision ID: c8e5f6a7b8d9
Revises: b7d4e5f6a7c8
Create Date: 2026-12-27 17:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8e5f6a7b8d9"
down_revision: Union[str, None] = "b7d4e5f6a7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "agent_memories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=255), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("last_message_id", sa.Integer(), nullable=True),
        sa.Column(
            "pending_messages",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key"),
    )
    op.create_index(
        op.f("ix_agent_memories_chat_id"),
        "agent_memories",
        ["chat_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index(op.f("ix_agent_memories_chat_id"), table_name="agent_memories")
    op.drop_table("agent_memories")
