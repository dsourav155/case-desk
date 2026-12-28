from collections.abc import Callable, Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.errors import InsufficientPrivilege, QueryCanceled

type Connect = Callable[[str], psycopg.Connection]

OWN = [("api", "app"), ("web", "auth")]
OTHER = [("api", "auth"), ("web", "app")]


@pytest.fixture
def probe(connect: Connect) -> Iterator[None]:
    """A table in each schema, made the way a later migration would make it."""
    migrator = connect("migrator")
    for schema in ("app", "auth"):
        migrator.execute(
            sql.SQL("CREATE TABLE {} (id bigserial PRIMARY KEY, note text)").format(
                sql.Identifier(schema, "probe")
            )
        )
    yield
    for schema in ("app", "auth"):
        migrator.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(schema, "probe")))


@pytest.mark.parametrize(("role", "schema"), OWN)
@pytest.mark.usefixtures("probe")
def test_role_reads_and_writes_its_own_schema(connect: Connect, role: str, schema: str) -> None:
    connection, table = connect(role), sql.Identifier(schema, "probe")
    connection.execute(sql.SQL("INSERT INTO {} (note) VALUES ('a')").format(table))
    connection.execute(sql.SQL("UPDATE {} SET note = 'b'").format(table))
    rows = connection.execute(sql.SQL("SELECT note FROM {}").format(table)).fetchall()
    assert rows == [("b",)]
    connection.execute(sql.SQL("DELETE FROM {}").format(table))


@pytest.mark.parametrize(("role", "schema"), OTHER)
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM {}",
        "INSERT INTO {} (note) VALUES ('a')",
        "UPDATE {} SET note = 'b'",
        "DELETE FROM {}",
    ],
)
@pytest.mark.usefixtures("probe")
def test_role_cannot_touch_the_other_schema(
    connect: Connect, role: str, schema: str, statement: str
) -> None:
    with pytest.raises(InsufficientPrivilege):
        connect(role).execute(sql.SQL(statement).format(sql.Identifier(schema, "probe")))


@pytest.mark.parametrize("role", ["api", "web"])
@pytest.mark.parametrize("schema", ["app", "auth", "public"])
def test_role_cannot_create_tables(connect: Connect, role: str, schema: str) -> None:
    with pytest.raises(InsufficientPrivilege):
        connect(role).execute(
            sql.SQL("CREATE TABLE {} (id int)").format(sql.Identifier(schema, "extra"))
        )


@pytest.mark.parametrize("role", ["api", "web"])
@pytest.mark.usefixtures("probe")
def test_role_cannot_drop_or_empty_its_tables(connect: Connect, role: str) -> None:
    table = sql.Identifier(dict(OWN)[role], "probe")
    for statement in ("DROP TABLE {}", "TRUNCATE {}"):
        with pytest.raises(InsufficientPrivilege):
            connect(role).execute(sql.SQL(statement).format(table))


def test_no_role_is_superuser_and_only_migrator_can_create(connect: Connect) -> None:
    rows = connect("migrator").execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls, rolreplication"
        " FROM pg_roles WHERE rolname IN ('migrator', 'api', 'web') ORDER BY rolname"
    )
    assert rows.fetchall() == [
        ("api", False, False, False, False, False),
        ("migrator", False, True, True, False, False),
        ("web", False, False, False, False, False),
    ]


@pytest.mark.parametrize("role", ["api", "web"])
def test_queries_have_a_time_limit(connect: Connect, role: str) -> None:
    connection = connect(role)
    assert connection.execute("SHOW statement_timeout").fetchone() == ("5s",)
    connection.execute("SET statement_timeout = '50ms'")
    with pytest.raises(QueryCanceled):
        connection.execute("SELECT pg_sleep(1)")


def test_api_can_compare_vectors(connect: Connect) -> None:
    row = connect("api").execute("SELECT '[1,0]'::vector <=> '[0,1]'::vector").fetchone()
    assert row == (1.0,)
