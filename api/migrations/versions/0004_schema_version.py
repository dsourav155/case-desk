"""Lets the API see which migrations have run, for its readiness check."""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("GRANT SELECT ON alembic_version TO api")
