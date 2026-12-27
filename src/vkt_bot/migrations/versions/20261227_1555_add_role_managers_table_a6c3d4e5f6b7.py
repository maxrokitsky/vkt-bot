"""add role_managers table.

Revision ID: a6c3d4e5f6b7
Revises: f5b2c3d4e5a6
Create Date: 2026-12-27 15:55:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a6c3d4e5f6b7"
down_revision: Union[str, None] = "f5b2c3d4e5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "role_managers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["chat_users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("role_id", "user_id", name="uq_role_managers_role_user"),
    )
    op.create_index(op.f("ix_role_managers_id"), "role_managers", ["id"], unique=True)
    op.create_index("ix_role_managers_user_id", "role_managers", ["user_id"])


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index("ix_role_managers_user_id", table_name="role_managers")
    op.drop_index(op.f("ix_role_managers_id"), table_name="role_managers")
    op.drop_table("role_managers")
