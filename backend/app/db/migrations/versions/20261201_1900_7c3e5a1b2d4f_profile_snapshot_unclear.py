"""profile_snapshot.unclear (unresolved contradictions)

Revision ID: 7c3e5a1b2d4f
Revises: 1d8de271366b
Create Date: 2026-12-01 19:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7c3e5a1b2d4f"
down_revision: str | Sequence[str] | None = "1d8de271366b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "profile_snapshot",
        sa.Column("unclear", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("profile_snapshot", "unclear")
