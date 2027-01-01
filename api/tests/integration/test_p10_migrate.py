"""Starting a release: migrations run first, maybe twice at once, maybe from an older version."""

import os
import subprocess
import sys

import psycopg

from casedesk.http.app import SCHEMA
from tests.conftest import API


def start_upgrade(url: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API,
        env={**os.environ, "MIGRATION_DATABASE_URL": url},
        stderr=subprocess.PIPE,
        text=True,
    )


def finish(upgrade: subprocess.Popen[str]) -> None:
    _, errors = upgrade.communicate(timeout=60)
    assert upgrade.returncode == 0, errors[-1000:]


def version(url: str) -> list[tuple[str]]:
    with psycopg.connect(url) as db:
        return db.execute("SELECT version_num FROM alembic_version").fetchall()


def test_two_servers_may_start_at_once(empty: str) -> None:
    for upgrade in [start_upgrade(empty) for _ in range(3)]:
        finish(upgrade)
    assert version(empty) == [(SCHEMA,)]


def test_an_older_version_starts_on_a_newer_database(empty: str) -> None:
    """Going back means starting the release before, and the database stays as it is."""
    finish(start_upgrade(empty))
    with psycopg.connect(empty) as db:
        db.execute("UPDATE alembic_version SET version_num = '9999'")
    finish(start_upgrade(empty))
    assert version(empty) == [("9999",)]


def test_an_unknown_version_that_is_not_newer_is_an_error(empty: str) -> None:
    finish(start_upgrade(empty))
    with psycopg.connect(empty) as db:
        db.execute("UPDATE alembic_version SET version_num = '0001x'")
    upgrade = start_upgrade(empty)
    upgrade.communicate(timeout=60)
    assert upgrade.returncode != 0
