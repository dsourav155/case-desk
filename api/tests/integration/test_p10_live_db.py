"""Setting up the live database: tables, a strong password for each role, and a check of both."""

import stat
from pathlib import Path

import psycopg
import pytest
from alembic.util import CommandError
from psycopg import sql

from casedesk.live_db import Addresses, check, other_addresses, set_up
from tests.conftest import API

HOST = "postgresql://owner:{}@db-1234{}.example.com/casedesk?{}"


@pytest.fixture
def owner(empty: str) -> str:
    """Written as an address, the way the host shows it."""
    return f"postgresql://migrator:migrator@127.0.0.1:5433/{psycopg.conninfo.conninfo_to_dict(empty)['dbname']}"


def same_as_role(role: str) -> str:
    """The passwords that the local roles have already, because every test database shares them."""
    return role


def test_each_service_gets_its_own_address_and_password() -> None:
    made = other_addresses(HOST.format("secret", "", "sslmode=require&channel_binding=require"))
    assert made.api.startswith("postgresql://api:")
    assert made.web.startswith("postgresql://web:")
    passwords = {psycopg.conninfo.conninfo_to_dict(url)["password"] for url in (made.api, made.web)}
    assert len(passwords) == 2
    assert all(isinstance(it, str) and len(it) >= 32 for it in passwords)
    # Encrypted, and nobody in between: each library has its own way of saying so.
    assert made.api.endswith("/casedesk?sslmode=require&channel_binding=require")
    assert made.web.endswith("/casedesk?sslmode=verify-full")


def test_the_shared_connection_address_becomes_the_direct_one() -> None:
    made = other_addresses(HOST.format("secret", "-pooler", "sslmode=require"))
    for url in made:
        assert "@db-1234.example.com/" in url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "psql 'postgresql://a:b@db.example.com/d?sslmode=require'",
        "https://console.neon.tech",
        "postgresql://owner@db.example.com/casedesk?sslmode=require",
        "postgresql://owner:secret@db.example.com/casedesk",
        "postgresql://owner:secret@db.example.com/casedesk?sslmode=prefer",
    ],
)
def test_an_unusable_address_is_refused_without_showing_it(url: str) -> None:
    with pytest.raises(ValueError, match="address") as refused:
        other_addresses(url)
    assert "secret" not in str(refused.value)


def test_an_empty_database_is_ready_afterwards(owner: str, tmp_path: Path) -> None:
    file = tmp_path / ".env.live"
    set_up(owner, file, API, same_as_role)
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    saved = dict(line.split("=", 1) for line in file.read_text().splitlines() if line[0] != "#")
    assert list(saved) == ["MIGRATION_DATABASE_URL", "DATABASE_URL", "WEB_DATABASE_URL"]
    assert check(Addresses.read(file)) == []


def test_it_never_replaces_passwords_that_are_in_use(owner: str, tmp_path: Path) -> None:
    file = tmp_path / ".env.live"
    file.write_text("kept")
    with pytest.raises(FileExistsError):
        set_up(owner, file, API, same_as_role)
    assert file.read_text() == "kept"


def test_a_failed_set_up_can_be_tried_again(owner: str, tmp_path: Path) -> None:
    file = tmp_path / ".env.live"
    with pytest.raises(psycopg.OperationalError):
        set_up(owner.replace(":migrator@", ":wrong@"), file, API, same_as_role)
    assert not file.exists()
    set_up(owner, file, API, same_as_role)


def test_a_set_up_that_breaks_halfway_leaves_no_file(owner: str, tmp_path: Path) -> None:
    file = tmp_path / ".env.live"
    with pytest.raises(CommandError):
        set_up(owner, file, tmp_path / "no-migrations-here", same_as_role)
    assert not file.exists()


@pytest.mark.parametrize(
    ("damage", "found"),
    [
        ("GRANT USAGE ON SCHEMA auth TO api", "api can reach the other service's tables"),
        ("GRANT SELECT ON auth.session TO api", "api can reach the other service's tables"),
        ("GRANT CREATE ON SCHEMA public TO web", "web can make tables"),
        ("REVOKE SELECT ON auth.session FROM web", "web can't read its own tables"),
        ("GRANT UPDATE ON app.audit_log TO api", "api can change the record of events"),
    ],
)
def test_a_wrong_right_is_found(owner: str, tmp_path: Path, damage: str, found: str) -> None:
    file = tmp_path / ".env.live"
    set_up(owner, file, API, same_as_role)
    with psycopg.connect(owner, autocommit=True) as db:
        db.execute(sql.SQL(damage))
    assert check(Addresses.read(file)) == [found]
