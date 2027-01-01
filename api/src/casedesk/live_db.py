"""Sets up the live database once: tables, a password for each service, and a check of both."""

import os
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Self
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg import sql

LOCAL = {"127.0.0.1", "localhost"}
SERVICES = {"api": ("app", "auth"), "web": ("auth", "app")}  # its own tables, and the other's


class Addresses(NamedTuple):
    """One for the migrations, one for each service."""

    owner: str
    api: str
    web: str

    @classmethod
    def read(cls, file: Path) -> Self:
        lines = [line for line in file.read_text().splitlines() if line and line[0] != "#"]
        return cls(*(line.split("=", 1)[1] for line in lines))

    def text(self) -> str:
        return (
            "# The live database. Never commit or send this file.\n"
            f"MIGRATION_DATABASE_URL={self.owner}\n"
            f"DATABASE_URL={self.api}\n"
            f"WEB_DATABASE_URL={self.web}\n"
        )


def strong(_role: str) -> str:
    return secrets.token_urlsafe(32)


def other_addresses(owner: str, password: Callable[[str], str] = strong) -> Addresses:
    """The same database for the two services. A refusal never repeats the address."""
    url = urlsplit(owner)
    if url.scheme not in ("postgresql", "postgres") or not (url.username and url.password):
        raise ValueError("that is not a database address with a user and a password")
    local = url.hostname in LOCAL
    if not local and parse_qs(url.query).get("sslmode") not in (["require"], ["verify-full"]):
        raise ValueError("the address must contain sslmode=require")
    # Migrations and our connection settings don't work through the host's shared connections.
    host = url.netloc.rpartition("@")[2].replace("-pooler.", ".", 1)

    def address(role: str, query: str) -> str:
        netloc = f"{role}:{password(role)}@{host}"
        return url._replace(netloc=netloc, query="" if local else query).geturl()

    return Addresses(
        url._replace(netloc=f"{url.netloc.rpartition('@')[0]}@{host}").geturl(),
        address("api", "sslmode=require&channel_binding=require"),
        address("web", "sslmode=verify-full"),
    )


def set_up(owner: str, file: Path, api: Path, password: Callable[[str], str] = strong) -> None:
    """Makes the tables and passwords, and saves the addresses in a file only its owner can read.

    `api` is the folder with the migrations. Raises FileExistsError rather than change passwords
    that the live services are using.
    """
    from alembic import command
    from alembic.config import Config

    made = other_addresses(owner, password)
    psycopg.connect(made.owner, connect_timeout=15).close()  # a wrong address ends here
    # Saved before the passwords are set, so they can't be lost in between.
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(made.text())
    try:
        config = Config(toml_file=api / "pyproject.toml")
        config.attributes["url"] = made.owner
        command.upgrade(config, "head")
        with psycopg.connect(made.owner) as db:
            for role, url in (("api", made.api), ("web", made.web)):
                db.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(urlsplit(url).password)
                    )
                )
    except BaseException:
        file.unlink()
        raise


def check(addresses: Addresses) -> list[str]:
    """Signs in as each service and looks at what it may do. Returns what is wrong."""
    wrong = []
    for role, url in (("api", addresses.api), ("web", addresses.web)):
        own, other = SERVICES[role]
        with _connect(url) as db:
            if urlsplit(url).hostname not in LOCAL and not db.pgconn.ssl_in_use:
                wrong.append(f"{role} is connected without encryption")
            row = db.execute(
                "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication"
                " OR EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid),"
                " has_schema_privilege('app', 'CREATE') OR has_schema_privilege('auth', 'CREATE')"
                " OR has_schema_privilege('public', 'CREATE'),"
                " has_schema_privilege(%(other)s, 'USAGE') OR EXISTS (SELECT FROM pg_class"
                "  WHERE relnamespace = %(other)s::regnamespace AND relkind = 'r'"
                "  AND has_table_privilege(oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE')),"
                " EXISTS (SELECT FROM pg_class WHERE relnamespace = %(own)s::regnamespace"
                "  AND relkind = 'r' AND NOT has_table_privilege(oid, 'SELECT')),"
                " EXISTS (SELECT FROM pg_class WHERE relnamespace = %(own)s::regnamespace"
                "  AND relname = 'audit_log' AND has_table_privilege(oid, 'UPDATE, DELETE'))"
                " FROM pg_roles r WHERE rolname = current_user",
                {"own": own, "other": other},
            ).fetchone()
        problems = (
            "has rights over the whole server",
            "can make tables",
            "can reach the other service's tables",
            "can't read its own tables",
            "can change the record of events",
        )
        assert row  # noqa: S101
        wrong += [f"{role} {problem}" for problem, yes in zip(problems, row, strict=True) if yes]
    return wrong


def _connect(url: str) -> psycopg.Connection:
    """The host may need some seconds before it knows a new password."""
    for _ in range(10):
        try:
            # How the certificate is checked differs between libraries, so here only: encrypted.
            mode = "prefer" if urlsplit(url).hostname in LOCAL else "require"
            return psycopg.connect(url, sslmode=mode, connect_timeout=15)
        except psycopg.OperationalError as error:
            last = error
            time.sleep(1)
    raise last
