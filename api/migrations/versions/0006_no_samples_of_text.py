"""The database's planning statistics no longer hold samples of anyone's text.

They are kept apart from the tables, so a sample would outlive the row it came from.
"""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    # SET STATISTICS 0 takes no new samples. Setting the type a column already has drops the old
    # ones, without rewriting the table.
    op.execute("""
        ALTER TABLE app.documents
            ALTER name SET STATISTICS 0, ALTER source_url SET STATISTICS 0,
            ALTER sha256 SET STATISTICS 0;
        ALTER TABLE app.pages ALTER text SET STATISTICS 0;
        ALTER TABLE app.passages ALTER text SET STATISTICS 0;  -- vectors are too long to be sampled
        ALTER TABLE app.passage_terms ALTER term SET STATISTICS 0;
        ALTER TABLE app.answers
            ALTER question SET STATISTICS 0, ALTER cache_key SET STATISTICS 0;
        ALTER TABLE app.answer_sentences ALTER text SET STATISTICS 0;
        ALTER TABLE app.citations
            ALTER quote SET STATISTICS 0, ALTER live_title SET STATISTICS 0,
            ALTER live_url SET STATISTICS 0;

        ALTER TABLE app.documents
            ALTER name TYPE text, ALTER source_url TYPE text, ALTER sha256 TYPE bytea;
        ALTER TABLE app.pages ALTER text TYPE text;
        ALTER TABLE app.passages ALTER text TYPE text;
        ALTER TABLE app.passage_terms ALTER term TYPE text;
        ALTER TABLE app.answers ALTER question TYPE text, ALTER cache_key TYPE bytea;
        ALTER TABLE app.answer_sentences ALTER text TYPE text;
        ALTER TABLE app.citations
            ALTER quote TYPE text, ALTER live_title TYPE text, ALTER live_url TYPE text;
    """)
