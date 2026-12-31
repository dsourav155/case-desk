"""An index to read one workspace's audit rows, newest first, however many others there are."""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("CREATE INDEX ON app.audit_log (workspace_id, id)")
