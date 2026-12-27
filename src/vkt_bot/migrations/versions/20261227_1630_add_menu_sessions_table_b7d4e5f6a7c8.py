"""add menu_sessions table.

Revision ID: b7d4e5f6a7c8
Revises: a6c3d4e5f6b7
Create Date: 2026-12-27 16:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b7d4e5f6a7c8"
down_revision: Union[str, None] = "a6c3d4e5f6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "menu_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("msg_id", sa.String(), nullable=False),
        sa.Column("screen", sa.String(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("awaiting_input", sa.String(), nullable=True),
        sa.Column("input_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chat_id", "msg_id", name="uq_menu_sessions_chat_msg"),
    )
    op.create_index(op.f("ix_menu_sessions_id"), "menu_sessions", ["id"], unique=True)
    op.create_index(op.f("ix_menu_sessions_user_id"), "menu_sessions", ["user_id"])
    op.create_index(
        op.f("ix_menu_sessions_expires_at"), "menu_sessions", ["expires_at"]
    )
    op.create_index(
        "ix_menu_sessions_user_input",
        "menu_sessions",
        ["user_id", "awaiting_input"],
    )


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index("ix_menu_sessions_user_input", table_name="menu_sessions")
    op.drop_index(op.f("ix_menu_sessions_expires_at"), table_name="menu_sessions")
    op.drop_index(op.f("ix_menu_sessions_user_id"), table_name="menu_sessions")
    op.drop_index(op.f("ix_menu_sessions_id"), table_name="menu_sessions")
    op.drop_table("menu_sessions")
