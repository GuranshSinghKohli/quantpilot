"""Remember the New York day of the last successful rolling split refresh."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A pre-existing status has no reliable freshness information.
    op.add_column("split_status", sa.Column("refreshed_on", sa.Date(), nullable=True), schema="league")


def downgrade() -> None:
    op.drop_column("split_status", "refreshed_on", schema="league")
