"""What may still be read. Everything else has expired and is waiting to be deleted."""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("""
        -- Ages are compared, not end dates, because a date could be too far away to exist.
        CREATE VIEW app.current_documents AS
            SELECT d.* FROM app.documents d JOIN app.workspaces w ON w.id = d.workspace_id
            WHERE w.retention_days IS NULL
                OR now() - d.created_at < make_interval(days => w.retention_days);

        -- An answer goes at the time set when it was saved, or earlier: when the owner has since
        -- chosen fewer days, or when a document that the model was given has expired.
        CREATE VIEW app.current_answers AS
            SELECT a.* FROM app.answers a JOIN app.workspaces w ON w.id = a.workspace_id
            WHERE a.expires_at > now()
                AND (a.is_sample
                    OR now() - a.created_at < make_interval(days => w.answer_retention_days))
                AND NOT EXISTS (
                    SELECT FROM app.answer_documents used WHERE used.answer_id = a.id
                    AND NOT EXISTS (
                        SELECT FROM app.current_documents d WHERE d.id = used.document_id));
    """)
