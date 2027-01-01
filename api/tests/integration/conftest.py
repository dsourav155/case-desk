"""Connections to the test database, and a check that every error reply is described."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest

from casedesk.http import app as web

type Connect = Callable[[str], psycopg.Connection]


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
