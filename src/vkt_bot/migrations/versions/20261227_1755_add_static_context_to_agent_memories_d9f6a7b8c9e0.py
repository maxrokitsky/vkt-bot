"""add static_context to agent_memories.

Revision ID: d9f6a7b8c9e0
Revises: c8e5f6a7b8d9
Create Date: 2026-12-27 17:55:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9f6a7b8c9e0"
down_revision: Union[str, None] = "c8e5f6a7b8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.add_column(
        "agent_memories",
        sa.Column(
            "static_context",
            sa.Text(),
            server_default="",
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_column("agent_memories", "static_context")
