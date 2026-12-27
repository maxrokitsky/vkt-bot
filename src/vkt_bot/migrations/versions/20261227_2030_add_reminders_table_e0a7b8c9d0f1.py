"""add reminders table.

Revision ID: e0a7b8c9d0f1
Revises: d9f6a7b8c9e0
Create Date: 2026-12-27 20:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e0a7b8c9d0f1"
down_revision: Union[str, None] = "d9f6a7b8c9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "reminders",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("chat_id", sa.String(length=128), nullable=False),
        sa.Column("parent_chat_id", sa.String(length=128), nullable=True),
        sa.Column("source_msg_id", sa.String(length=128), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("mention_user_ids", sa.JSON(), nullable=False),
        sa.Column("mention_role_ids", sa.JSON(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("context_summary", sa.Text(), nullable=True),
        sa.Column("remind_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recurrence_cron", sa.String(length=64), nullable=True),
        sa.Column("recurrence_label", sa.String(length=128), nullable=True),
        sa.Column("recurrence_end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("run_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column(
            "max_attempts", sa.SmallInteger(), nullable=False, server_default="3"
        ),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sent_msg_id", sa.String(length=128), nullable=True),
        sa.Column("last_sent_text", sa.Text(), nullable=True),
        sa.Column("last_agent_session_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_reminders_id"), "reminders", ["id"], unique=True)
    op.create_index(
        "ix_reminders_status_remind_at", "reminders", ["status", "remind_at"]
    )
    op.create_index("ix_reminders_chat_status", "reminders", ["chat_id", "status"])
    op.create_index(
        "ix_reminders_creator_status", "reminders", ["created_by", "status"]
    )


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index("ix_reminders_creator_status", table_name="reminders")
    op.drop_index("ix_reminders_chat_status", table_name="reminders")
    op.drop_index("ix_reminders_status_remind_at", table_name="reminders")
    op.drop_index(op.f("ix_reminders_id"), table_name="reminders")
    op.drop_table("reminders")
