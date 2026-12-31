from collections.abc import Callable

import psycopg
import pytest
from psycopg import errors, sql

type Connect = Callable[[str], psycopg.Connection]


@pytest.mark.parametrize("table", ["user", "session", "account", "verification", "jwks"])
def test_only_the_web_app_can_read_the_sign_in_tables(connect: Connect, table: str) -> None:
    query = sql.SQL("SELECT count(*) FROM auth.{}").format(sql.Identifier(table))
    assert connect("web").execute(query).fetchone() == (0,)
    with pytest.raises(errors.InsufficientPrivilege):
        connect("api").execute(query)


def test_no_samples_of_names_or_addresses_are_kept(connect: Connect) -> None:
    rows = connect("migrator").execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'auth.\"user\"'::regclass"
        " AND attstattarget = 0"
    )
    assert {name for (name,) in rows} == {"name", "email", "image"}
