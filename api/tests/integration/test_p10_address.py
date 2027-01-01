"""New visitors can be made for free, so their questions are counted for each address too."""

import io
import logging
from collections.abc import Callable, Iterator
from threading import Thread
from typing import Any

import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.http.app import create_app
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

SIGNER = Signer()


@pytest.fixture(scope="module")
def keys_url() -> Iterator[str]:
    with serve(SIGNER, 0) as server:
        Thread(target=server.serve_forever).start()
        yield f"http://127.0.0.1:{server.server_port}/api/auth/jwks"
        server.shutdown()


@pytest.fixture
def client(address: Callable[[str], str], keys_url: str) -> Iterator[TestClient]:
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app) as client:
        yield client


@pytest.fixture
def place(address: Callable[[str], str]) -> Iterator[str]:
    id = new_id()
    with psycopg.connect(address("migrator"), autocommit=True) as db:
        db.execute("INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, 'C', true)", (id,))
        yield id
        db.execute("DELETE FROM app.workspaces")


def ask(
    client: TestClient, place: str, user: str, *, visitor: bool = True, **headers: Any
) -> tuple[int, int]:
    """The status, and how long to wait."""
    reply = client.post(
        f"/v1/workspaces/{place}/answers",
        json={"question": "Was the runway wet?"},
        headers={
            "authorization": f"Bearer {SIGNER.token(user, visitor=visitor)}",
            **{name.replace("_", "-"): value for name, value in headers.items()},
        },
    )
    return reply.status_code, int(reply.headers.get("retry-after", 0))


def use_up(client: TestClient, place: str, **headers: Any) -> None:
    """Forty questions, by ten new visitors."""
    for n in range(40):
        assert ask(client, place, f"new{n // 4}", **headers)[0] == 200


def test_new_visitors_from_one_address_share_forty_questions_a_day(
    client: TestClient, place: str
) -> None:
    use_up(client, place, cf_connecting_ip="203.0.113.5")
    status, wait = ask(client, place, "another", cf_connecting_ip="203.0.113.5")
    assert status == 429
    assert wait > 86_000
    # Others are not held up by it, and neither is someone who signed in with GitHub.
    assert ask(client, place, "another", cf_connecting_ip="203.0.113.6")[0] == 200
    assert ask(client, place, "ann", visitor=False, cf_connecting_ip="203.0.113.5")[0] == 200


def test_a_made_up_address_does_not_help(client: TestClient, place: str) -> None:
    """Anyone can write these two. The host passes the first one on as it came."""
    use_up(client, place, cf_connecting_ip="203.0.113.5")
    made_up: dict[str, Any] = {"x_forwarded_for": "198.51.100.1", "x_real_ip": "198.51.100.1"}
    status, _ = ask(client, place, "another", cf_connecting_ip="203.0.113.5", **made_up)
    assert status == 429


def test_one_line_with_many_addresses_counts_once(client: TestClient, place: str) -> None:
    """Whoever has one IPv6 address can use the 2^64 next to it."""
    use_up(client, place, cf_connecting_ip="2001:db8:1:2::1")
    assert ask(client, place, "x", cf_connecting_ip="2001:db8:1:2:ffff::9")[0] == 429
    assert ask(client, place, "x", cf_connecting_ip="2001:db8:1:3::1")[0] == 200


@pytest.mark.parametrize("header", [{}, {"cf_connecting_ip": "not an address"}])
def test_without_a_usable_address_everyone_shares_one_count(
    client: TestClient, place: str, header: dict[str, str]
) -> None:
    """If the host ever stops sending it, the limit gets stricter instead of disappearing."""
    use_up(client, place, **header)
    assert ask(client, place, "another")[0] == 429


def test_the_address_is_not_logged(
    client: TestClient, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    written = io.StringIO()
    setup_logging("debug", written)
    for _ in range(41):
        ask(client, place, new_id(), cf_connecting_ip="203.0.113.5")
    assert "/answers" in written.getvalue()
    assert "203.0.113" not in written.getvalue()
