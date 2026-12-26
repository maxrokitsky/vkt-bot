"""add api_logs table.

Revision ID: e4a1b2c3d4f5
Revises: b35d4c449bb0
Create Date: 2026-12-26 19:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e4a1b2c3d4f5"
down_revision: Union[str, None] = "b35d4c449bb0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrades db schema."""
    op.create_table(
        "api_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "ts",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("path", sa.String(length=128), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("request_params", sa.JSON(), nullable=True),
        sa.Column("response_body", sa.JSON(), nullable=True),
        sa.Column("response_text", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_api_logs_ts", "api_logs", ["ts"], unique=False)
    op.create_index("ix_api_logs_path", "api_logs", ["path"], unique=False)
    op.create_index(
        "ix_api_logs_status_code", "api_logs", ["status_code"], unique=False
    )
    op.create_index("ix_api_logs_ok", "api_logs", ["ok"], unique=False)
    op.create_index("ix_api_logs_trace_id", "api_logs", ["trace_id"], unique=False)
    op.create_index("ix_api_logs_path_ts", "api_logs", ["path", "ts"], unique=False)
    op.create_index("ix_api_logs_ok_ts", "api_logs", ["ok", "ts"], unique=False)


def downgrade() -> None:
    """Downgrades db schema."""
    op.drop_index("ix_api_logs_ok_ts", table_name="api_logs")
    op.drop_index("ix_api_logs_path_ts", table_name="api_logs")
    op.drop_index("ix_api_logs_trace_id", table_name="api_logs")
    op.drop_index("ix_api_logs_ok", table_name="api_logs")
    op.drop_index("ix_api_logs_status_code", table_name="api_logs")
    op.drop_index("ix_api_logs_path", table_name="api_logs")
    op.drop_index("ix_api_logs_ts", table_name="api_logs")
    op.drop_table("api_logs")
