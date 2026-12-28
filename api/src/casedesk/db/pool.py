"""Shared database connections."""

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool


def open_pool(url: str, *, timeout: float = 10) -> AsyncConnectionPool[AsyncConnection]:
    """Use with `async with`. Opens even while the database is down; requests then fail.

    Connections commit each statement by itself, so nothing stays locked during a slow model call.
    Statements that belong together go inside `connection.transaction()`.
    """
    return AsyncConnectionPool(
        url,
        connection_class=AsyncConnection,
        kwargs={"autocommit": True},
        # None are kept open just in case, so a host that sleeps when idle is not woken for them.
        min_size=0,
        max_size=5,
        timeout=timeout,
        # The server may have closed a connection since its last use.
        check=AsyncConnectionPool.check_connection,
        open=False,
    )
