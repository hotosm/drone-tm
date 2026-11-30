"""add thermal orthophoto final output

Revision ID: 681cf19e5a9b
Revises: 072ee3887117
Create Date: 2026-11-26 15:30:51.344663

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "681cf19e5a9b"
down_revision: str | None = "072ee3887117"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Alembic does not autogenerate new enum values.
    op.execute("ALTER TYPE finaloutput ADD VALUE IF NOT EXISTS 'THERMAL_ORTHOPHOTO'")


def downgrade() -> None:
    # Postgres cannot drop an enum value, so THERMAL_ORTHOPHOTO stays in finaloutput.
    pass
