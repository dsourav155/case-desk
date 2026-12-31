from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, LiteralString

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import errors

type Connect = Callable[[str], psycopg.Connection]

API = Path(__file__).parents[2]
TABLES = {
    "workspaces",
    "memberships",
    "invites",
    "documents",
    "pages",
    "passages",
    "passage_terms",
    "answers",
    "answer_sentences",
    "citations",
    "answer_documents",
    "assistant_steps",
    "usage_events",
    "usage_days",
    "audit_log",
}
# Kept when a workspace goes: they hold ids and numbers only.
RECORDS = {"usage_events", "usage_days", "audit_log"}

# One row in every table. Workspace w1 has a ready document that was given to an answer.
SEED = """
INSERT INTO app.workspaces (id, name) VALUES ('w1', 'One'), ('w2', 'Two');
INSERT INTO app.memberships (workspace_id, user_id, role) VALUES ('w1', 'u1', 'owner');
INSERT INTO app.invites (id, workspace_id, token_hash, role, expires_at)
    VALUES ('i1', 'w1', decode(repeat('ab', 32), 'hex'), 'viewer', now());
INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count, char_count, status,
                           uploaded_by)
    VALUES ('d1', 'w1', 'a.pdf', decode(repeat('ab', 32), 'hex'), 'application/pdf', 1, 9, 'ready', 'u1');
INSERT INTO app.pages (document_id, number, start_offset, text) VALUES ('d1', 1, 0, 'Some text');
INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page, start_offset, end_offset,
                          text, term_count)
    VALUES ('p1', 'w1', 'd1', 0, 1, 0, 9, 'Some text', 1);
INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf) VALUES ('w1', 'text', 'p1', 1);
INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status, model, expires_at)
    VALUES ('a1', 'w1', 'u1', 'documents', 'What?', 'answered', 'fake', now());
INSERT INTO app.answer_sentences (answer_id, ordinal, text) VALUES ('a1', 0, 'Text.');
INSERT INTO app.citations (id, answer_id, ordinal, quote, document_id, start_offset, end_offset,
                           page)
    VALUES ('c1', 'a1', 0, 'Some text', 'd1', 0, 9, 1);
INSERT INTO app.answer_documents (answer_id, document_id) VALUES ('a1', 'd1');
INSERT INTO app.assistant_steps (answer_id, number, tool, outcome, duration_ms, result_bytes)
    VALUES ('a1', 1, 'search_documents', 'ok', 5, 100);
INSERT INTO app.usage_events (id, workspace_id, user_id, request_id, kind, model, input_tokens,
                              output_tokens, neurons, list_price_usd, latency_ms)
    VALUES ('e1', 'w1', 'u1', 'r1', 'chat', 'fake', 10, 5, 1, 0.00001, 20);
INSERT INTO app.usage_days (scope, day, neurons) VALUES ('app', '2026-01-01', 1);
INSERT INTO app.audit_log (workspace_id, actor, action, target, result, request_id)
    VALUES ('w1', 'u1', 'document_uploaded', 'd1', 'ok', 'r1');
"""

# Turns the citation into one of a live record.
LIVE: LiteralString = (
    "UPDATE app.citations SET document_id = NULL, start_offset = NULL, end_offset = NULL,"
    " page = NULL, live_title = 'x', live_url = 'https://example.com', fetched_at = now()"
)


def seeded(connection: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """Everything a test does is rolled back, because audit rows can't be deleted."""
    with connection.transaction(force_rollback=True):
        connection.execute(SEED)
        yield connection


@pytest.fixture
def db(connect: Connect) -> Iterator[psycopg.Connection]:
    yield from seeded(connect("api"))


@pytest.fixture
def owner_db(connect: Connect) -> Iterator[psycopg.Connection]:
    yield from seeded(connect("migrator"))


def count(db: psycopg.Connection, table: str) -> int:
    row = db.execute(f"SELECT count(*) FROM app.{table}").fetchone()  # noqa: S608
    assert row
    return int(row[0])


def test_the_tables_are_the_planned_ones_and_all_are_dated(connect: Connect) -> None:
    rows = connect("migrator").execute(
        "SELECT t.table_name, c.is_nullable, c.data_type, c.column_default"
        " FROM information_schema.tables t LEFT JOIN information_schema.columns c"
        " ON c.table_schema = 'app' AND c.table_name = t.table_name"
        " AND c.column_name = 'created_at' WHERE t.table_schema = 'app'"
        " AND t.table_type = 'BASE TABLE'"
    )
    dated = ("NO", "timestamp with time zone", "now()")
    assert {name: rest for name, *rest in rows} == {name: list(dated) for name in TABLES}


def test_upgrading_again_changes_nothing(connect: Connect, database: str) -> None:
    connection = connect("migrator")
    before = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    config = Config(toml_file=API / "pyproject.toml")
    config.attributes["url"] = connection.info.dsn + " password=migrator"
    command.upgrade(config, "head")
    assert connection.execute("SELECT version_num FROM alembic_version").fetchall() == before


def test_api_can_write_every_table(db: psycopg.Connection) -> None:
    assert all(count(db, table) >= 1 for table in TABLES)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.documents SET status = 'done'",
        "UPDATE app.documents SET status = 'failed'",  # without saying why
        "UPDATE app.documents SET source_url = 'http://example.com'",
        "UPDATE app.documents SET source_url = 'javascript:alert(1)'",
        "UPDATE app.documents SET sha256 = 'short'",
        "UPDATE app.documents SET mime = 'text/html'",
        "UPDATE app.memberships SET role = 'admin'",
        "UPDATE app.invites SET role = 'owner'",
        "UPDATE app.answers SET mode = 'chat'",
        "UPDATE app.answers SET status = 'done'",
        "UPDATE app.passages SET end_offset = start_offset",
        "UPDATE app.workspaces SET daily_neurons = -1",
        "UPDATE app.workspaces SET retention_days = 0",
        "UPDATE app.usage_days SET neurons = -1",
        # A citation is a place in a document or a live record: never both, never neither.
        "UPDATE app.citations SET document_id = NULL",
        "UPDATE app.citations SET page = NULL",
        "UPDATE app.citations SET live_url = 'https://example.com'",
        LIVE.replace("https", "http"),
    ],
)
def test_bad_values_are_refused(db: psycopg.Connection, statement: Any) -> None:
    with pytest.raises(errors.CheckViolation):
        db.execute(statement)


def test_a_live_citation_is_accepted(db: psycopg.Connection) -> None:
    db.execute(LIVE)


@pytest.mark.parametrize("table", ["passages", "passage_terms"])
def test_a_row_cannot_be_filed_under_another_workspace(db: psycopg.Connection, table: str) -> None:
    with pytest.raises(errors.ForeignKeyViolation):
        db.execute(f"UPDATE app.{table} SET workspace_id = 'w2'")  # noqa: S608


def test_same_file_once_per_workspace(db: psycopg.Connection) -> None:
    copy: Any = (
        "INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count, char_count,"
        " status, uploaded_by) SELECT %s, %s, name, sha256, mime, page_count, char_count, status,"
        " uploaded_by FROM app.documents WHERE id = 'd1'"
    )
    db.execute(copy, ["d2", "w2"])
    with pytest.raises(errors.UniqueViolation):
        db.execute(copy, ["d3", "w1"])


def test_document_cannot_go_while_an_answer_made_from_it_remains(db: psycopg.Connection) -> None:
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute("DELETE FROM app.documents WHERE id = 'd1'")
    db.execute("DELETE FROM app.answers WHERE id = 'a1'")
    db.execute("DELETE FROM app.documents WHERE id = 'd1'")
    for table in ("pages", "passages", "passage_terms", "answer_sentences", "citations"):
        assert count(db, table) == 0, table


def test_deleting_a_workspace_leaves_only_records(db: psycopg.Connection) -> None:
    db.execute("DELETE FROM app.workspaces")
    assert {table for table in TABLES if count(db, table)} == RECORDS


@pytest.mark.parametrize(
    "statement", ["UPDATE app.audit_log SET actor = 'x'", "DELETE FROM app.audit_log"]
)
def test_api_may_only_add_and_read_audit_rows(db: psycopg.Connection, statement: Any) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        db.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.audit_log SET actor = 'x'",
        "DELETE FROM app.audit_log",
        "TRUNCATE app.audit_log",
    ],
)
def test_even_the_table_owner_cannot_change_audit_rows(
    owner_db: psycopg.Connection, statement: Any
) -> None:
    with pytest.raises(errors.RaiseException, match="append-only"):
        owner_db.execute(statement)


def test_every_foreign_key_has_an_index(connect: Connect) -> None:
    """Without one, each delete reads the whole table that points at the deleted row."""
    missing = connect("migrator").execute("""
        SELECT c.conrelid::regclass, c.conname FROM pg_constraint c
        WHERE c.contype = 'f' AND c.connamespace = 'app'::regnamespace AND NOT EXISTS (
            SELECT FROM pg_index i WHERE i.indrelid = c.conrelid
            AND (i.indkey::int2[])[0:cardinality(c.conkey) - 1] @> c.conkey
            AND i.indpred IS NULL)
    """)
    assert missing.fetchall() == []


def test_meaning_search_uses_its_index(db: psycopg.Connection) -> None:
    db.execute("SET LOCAL enable_seqscan = off")
    plan = db.execute(
        "EXPLAIN SELECT id FROM app.passages"
        " ORDER BY embedding <=> array_fill(1, ARRAY[1024])::vector LIMIT 5"
    ).fetchall()
    assert "passages_embedding_idx" in str(plan)
