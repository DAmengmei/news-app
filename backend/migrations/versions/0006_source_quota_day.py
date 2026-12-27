"""track the UTC day of source daily quota usage

Revision ID: 0006_source_quota_day
Revises: 0005_indexes_seeds
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_source_quota_day"
down_revision: Union[str, None] = "0005_indexes_seeds"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sources",
        sa.Column(
            "quota_day",
            sa.Date(),
            server_default=sa.text("(now() AT TIME ZONE 'UTC')::date"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("sources", "quota_day")
