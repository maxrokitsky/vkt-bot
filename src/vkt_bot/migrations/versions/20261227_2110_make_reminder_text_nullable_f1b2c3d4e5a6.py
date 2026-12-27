"""make reminder text nullable.

Revision ID: f1b2c3d4e5a6
Revises: e0a7b8c9d0f1
Create Date: 2026-12-27 21:10:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1b2c3d4e5a6"
down_revision: Union[str, None] = "e0a7b8c9d0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.alter_column(
        "reminders",
        "text",
        existing_type=sa.Text(),
        nullable=True,
    )


def downgrade() -> None:
    """Downgrades db schema."""
    op.execute("UPDATE reminders SET text = '' WHERE text IS NULL")
    op.alter_column(
        "reminders",
        "text",
        existing_type=sa.Text(),
        nullable=False,
    )
