"""Rules for every test: async tests run on asyncio, and nothing reaches the internet.

Tests that ask for a database get one for each worker, copied from a migrated template.
"""

import hashlib
import os
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

API = Path(__file__).parents[1]
ADMIN_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://migrator:migrator@127.0.0.1:5433/postgres"
)
LOCAL = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True, scope="session")
def no_internet() -> Iterator[None]:
    """Covers Python sockets. The database driver has its own and only ever gets a local address."""
    lookup, connect = socket.getaddrinfo, socket.socket.connect

    def local_lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in LOCAL:
            raise AssertionError(f"a test tried to reach the internet: {host}")
        return lookup(host, *args, **kwargs)

    def local_connect(self: socket.socket, address: Any) -> None:
        if self.family != socket.AF_UNIX and address[0] not in LOCAL:
            raise AssertionError(f"a test tried to reach the internet: {address[0]}")
        connect(self, address)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", local_lookup)
        patch.setattr(socket.socket, "connect", local_connect)
        yield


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


@pytest.fixture(autouse=True)
def fresh_allowance(request: pytest.FixtureRequest) -> Iterator[None]:
    """The day's count is for the whole app, so what one test uses must not refuse another."""
    yield
    role = "migrator"
    if "database" in request.fixturenames:
        url = make_conninfo(
            ADMIN_URL,
            dbname=request.getfixturevalue("database"),
            user=role,
            password=role,
        )
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute("DELETE FROM app.usage_days")
