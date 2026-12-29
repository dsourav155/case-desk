"""Words of the passages that were saved before word search existed."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute("""
        INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf)
        SELECT p.workspace_id, word.lexeme, p.id, cardinality(word.positions)
        FROM app.passages p, unnest(to_tsvector('english', p.text)) word;

        UPDATE app.passages p SET term_count = words.total
        FROM (SELECT passage_id, sum(tf) AS total FROM app.passage_terms GROUP BY passage_id) words
        WHERE words.passage_id = p.id;
    """)
