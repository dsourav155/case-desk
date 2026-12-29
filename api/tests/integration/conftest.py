"""Gives each test worker its own database, copied from a migrated template."""

import hashlib
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from casedesk.http import app as web

API = Path(__file__).parents[2]
ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://migrator:migrator@127.0.0.1:5433/postgres"
)

type Connect = Callable[[str], psycopg.Connection]


def _template(admin: psycopg.Connection) -> str:
    """Named after the migrations' content, so changing one makes a new template."""
    digest = hashlib.sha256()
    for file in sorted((API / "migrations").rglob("*.py")):
        digest.update(file.read_bytes())
    prefix = "casedesk_template_"
    name = prefix + digest.hexdigest()[:12]
    existing = [
        row[0]
        for row in admin.execute(
            "SELECT datname FROM pg_database WHERE starts_with(datname, %s)", (prefix,)
        )
    ]
    for old in existing:
        if old != name:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(old)))
    if name not in existing:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    config = Config(toml_file=API / "pyproject.toml")
    config.attributes["url"] = make_conninfo(ADMIN_URL, dbname=name)
    command.upgrade(config, "head")
    return name


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    if conninfo_to_dict(ADMIN_URL).get("host") not in ("127.0.0.1", "localhost"):
        pytest.exit("Tests create and drop databases, so they only run on a local server.")
    try:
        admin = psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.exit("No test database. Start it with: make db-up")
    name = "casedesk_test_" + os.environ.get("PYTEST_XDIST_WORKER", "main")
    with admin:
        # Held until the tests end, so a second run waits instead of dropping this one's database.
        admin.execute("SELECT pg_advisory_lock(hashtext(%s))", (name,))
        # One worker at a time: a template can't be copied while someone is connected to it.
        admin.execute("SELECT pg_advisory_lock(hashtext('casedesk_template'))")
        template = _template(admin)
        test_db = sql.Identifier(name)
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(test_db))
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(test_db, sql.Identifier(template))
        )
        admin.execute("SELECT pg_advisory_unlock(hashtext('casedesk_template'))")
        yield name


@pytest.fixture
def address(database: str) -> Callable[[str], str]:
    """The test database's address for a role. Local passwords equal the role names."""
    return lambda role: make_conninfo(ADMIN_URL, dbname=database, user=role, password=role)


@pytest.fixture
def connect(address: Callable[[str], str]) -> Iterator[Connect]:
    """Connects as migrator, api or web."""
    opened: list[psycopg.Connection] = []

    def _connect(role: str) -> psycopg.Connection:
        opened.append(psycopg.connect(address(role), autocommit=True))
        return opened[-1]

    yield _connect
    for connection in opened:
        connection.close()


@pytest.fixture(scope="session")
def described() -> dict[tuple[str, str], str]:
    """The replies the API description promises for each route, as text."""
    return {
        (method.upper(), path): json.dumps(operation["responses"])
        for path, methods in json.loads(web.description())["paths"].items()
        for method, operation in methods.items()
    }


@pytest.fixture(autouse=True)
def every_error_is_described(
    described: dict[tuple[str, str], str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Whatever else a test checks: an error that a route gives must be in the description."""
    respond = web._respond
    missing = set()

    async def noting(request: Any, error: Exception) -> Any:
        reply = await respond(request, error)
        route = request.method, getattr(request.scope.get("route"), "path", "")
        code = request.state.failure[0]
        if route in described and f'"{code}"' not in described[route]:
            missing.add((*route, code))
        return reply

    monkeypatch.setattr(web, "_respond", noting)
    yield
    assert not missing
