import asyncio
import io
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import quote

import httpx2
import psycopg
import pypdf
import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.errors import AppError
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.http.app import create_app
from casedesk.http.documents import in_time
from casedesk.intake.extract import Extractor
from casedesk.intake.upload import FileInfo, Uploader
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

FILES = Path("tests/fixtures")
SIGNER = Signer()


@pytest.fixture(scope="module")
def keys_url() -> Iterator[str]:
    with serve(SIGNER, 0) as server:
        Thread(target=server.serve_forever).start()
        yield f"http://127.0.0.1:{server.server_port}/api/auth/jwks"
        server.shutdown()


@pytest.fixture
def db(address: Callable[[str], str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(address("migrator"), autocommit=True) as connection:
        yield connection
        connection.execute("DELETE FROM app.workspaces")


@pytest.fixture
def client(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection
) -> Iterator[TestClient]:
    """Asks for db so that the app, with its background worker, stops before the clean-up."""
    settings = load_settings(
        {
            "DATABASE_URL": address("api"),
            "CASE_JWKS_URL": keys_url,
            "CASE_MAX_FILE_MB": "1",
            "CASE_MAX_PAGES": "2",
        }
    )
    with TestClient(create_app(settings)) as client:
        client.headers["authorization"] = f"Bearer {SIGNER.token('ann')}"
        yield client


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    return make_place(db)


def make_place(db: psycopg.Connection, role: str = "owner") -> str:
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Case')", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'ann', %s)", (id, role))
    return id


def upload(
    client: TestClient, place: str, data: bytes, name: str = "a.txt", **headers: str
) -> httpx2.Response:
    given = {"x-file-name": quote(name)} | {k.replace("_", "-"): v for k, v in headers.items()}
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/documents", content=data, headers=given
    )
    return reply


def wait_until_done(client: TestClient, place: str, id: str) -> dict[str, Any]:
    for _ in range(50):  # few enough for the rate limit
        found: dict[str, Any] = client.get(f"/v1/workspaces/{place}/documents/{id}").json()["data"]
        if found["status"] != "processing":
            return found
        time.sleep(0.2)
    raise AssertionError("still processing")


def four_pages() -> bytes:
    writer, whole = pypdf.PdfWriter(), io.BytesIO()
    for _ in range(2):
        writer.append(FILES / "clean.pdf")
    writer.write(whole)
    return whole.getvalue()


def test_from_upload_to_ready_to_a_page(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    data = (FILES / "clean.pdf").read_bytes()
    reply = upload(
        client, place, data, "folder/Bericht é.pdf", x_source_url="https://example.org/r.pdf#x"
    )
    assert reply.status_code == 202
    new = reply.json()["data"]
    assert (new["name"], new["status"]) == ("Bericht é.pdf", "processing")
    assert new["source_url"] == "https://example.org/r.pdf"
    assert set(new) == {
        "id", "name", "source_url", "mime", "page_count", "char_count", "status", "error_code",
        "created_at",
    }  # fmt: skip

    done = wait_until_done(client, place, new["id"])
    assert done == new | {"status": "ready"}
    counted = "SELECT count(*), count(embedding) FROM app.passages WHERE document_id = %s"
    passages, vectors = db.execute(counted, (new["id"],)).fetchone() or (0, 0)
    assert passages == vectors > 0

    last = done["page_count"]
    page = client.get(f"/v1/workspaces/{place}/documents/{new['id']}/pages/{last}").json()["data"]
    row = db.execute(
        "SELECT start_offset, text FROM app.pages WHERE document_id = %s AND number = %s",
        (new["id"], last),
    ).fetchone()
    assert row is not None
    assert page == {
        "document_id": new["id"],
        "document_name": "Bericht é.pdf",
        "page_count": last,
        "number": last,
        "start_offset": row[0],
        "text": row[1],
        "original_url": f"https://example.org/r.pdf#page={last}",
    }
    assert db.execute(
        "SELECT actor, action, target, result, request_id FROM app.audit_log"
        " WHERE workspace_id = %s",
        (place,),
    ).fetchall() == [("ann", "upload", new["id"], "done", reply.json()["request_id"])]


@pytest.mark.parametrize(
    ("source", "link"), [("https://example.org/a.txt", "https://example.org/a.txt"), (None, None)]
)
def test_only_a_pdf_link_names_the_page(
    client: TestClient, place: str, source: str | None, link: str | None
) -> None:
    headers = {"x_source_url": source} if source else {}
    id = upload(client, place, b"Some text.", **headers).json()["data"]["id"]
    page = client.get(f"/v1/workspaces/{place}/documents/{id}/pages/1").json()["data"]
    assert (page["text"], page["original_url"]) == ("Some text.", link)


def test_the_same_file_again(client: TestClient, db: psycopg.Connection, place: str) -> None:
    first = upload(client, place, b"Same", "one.txt")
    again = upload(client, place, b"Same", "two.txt")
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["data"]["id"] == first.json()["data"]["id"]
    assert again.json()["data"]["name"] == "one.txt"
    rows = db.execute("SELECT 1 FROM app.audit_log WHERE workspace_id = %s", (place,)).fetchall()
    assert len(rows) == 1


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        ((FILES / "locked.pdf").read_bytes(), 422, "ENCRYPTED_FILE"),
        ((FILES / "damaged.pdf").read_bytes(), 422, "DAMAGED_FILE"),
        ((FILES / "scan.pdf").read_bytes(), 422, "NO_TEXT"),
        (b"\x89PNG\r\n\x1a\n\x00\x00", 415, "UNSUPPORTED_FILE"),
        (b"a" * (2**20 + 1), 413, "PAYLOAD_TOO_LARGE"),
        (b"", 422, "NO_TEXT"),
        (four_pages(), 422, "TOO_MANY_PAGES"),
    ],
)
def test_files_that_cannot_be_used(
    client: TestClient, db: psycopg.Connection, place: str, data: bytes, status: int, code: str
) -> None:
    reply = upload(client, place, data)
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)
    assert db.execute("SELECT 1 FROM app.documents").fetchall() == []


@pytest.mark.parametrize(
    ("headers", "field"),
    [
        ({}, "header.x-file-name"),
        ({"x-file-name": "%FF"}, "header.x-file-name"),
        ({"x-file-name": "a" * 2001}, "header.x-file-name"),
        ({"x-file-name": "a", "x-source-url": "http://private.example"}, "header.x-source-url"),
        ({"x-file-name": "a", "x-source-url": "https://me:private@x.org"}, "header.x-source-url"),
    ],
)
def test_wrong_headers(client: TestClient, place: str, headers: dict[str, str], field: str) -> None:
    reply = client.post(f"/v1/workspaces/{place}/documents", content=b"x", headers=headers)
    assert reply.status_code == 422
    error = reply.json()["error"]
    assert (error["code"], [d["field"] for d in error["details"]]) == ("VALIDATION_ERROR", [field])
    assert "private" not in reply.text


def test_a_viewer_can_read_but_not_upload(client: TestClient, db: psycopg.Connection) -> None:
    place = make_place(db, "viewer")
    assert upload(client, place, b"x").status_code == 403
    assert client.get(f"/v1/workspaces/{place}/documents").json()["data"] == {
        "items": [],
        "next_cursor": None,
    }


def test_another_workspaces_document_looks_like_none(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    theirs = upload(client, place, b"Theirs").json()["data"]["id"]
    mine = make_place(db)
    for end in ("", "/pages/1"):
        replies = [
            client.get(f"/v1/workspaces/{mine}/documents/{id}{end}")
            for id in (theirs, new_id(), "x", "%00")
        ]
        assert {reply.status_code for reply in replies} == {404}
        assert len({json.dumps(reply.json() | {"request_id": ""}) for reply in replies}) == 1
    assert client.get(f"/v1/workspaces/{mine}/documents").json()["data"]["items"] == []


@pytest.mark.parametrize(
    ("number", "status"), [("0", 404), ("-1", 404), ("2", 404), ("9" * 30, 404), ("x", 422)]
)
def test_pages_that_do_not_exist(client: TestClient, place: str, number: str, status: int) -> None:
    id = upload(client, place, b"One page").json()["data"]["id"]
    reply = client.get(f"/v1/workspaces/{place}/documents/{id}/pages/{number}")
    assert reply.status_code == status


def test_the_list_comes_in_parts_newest_first(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    ids = [upload(client, place, f"File {n}".encode()).json()["data"]["id"] for n in range(5)]
    # Two made at the same moment must not hide each other at the edge of a part.
    db.execute("UPDATE app.documents SET created_at = '2026-01-01' WHERE id = ANY(%s)", (ids[1:4],))
    in_order = [ids[4], ids[0], ids[3], ids[2], ids[1]]
    seen: list[str] = []
    cursor: str | None = None
    sizes = []
    for _ in range(9):  # not forever, if the order is ever wrong
        params: dict[str, str] = {"limit": "2"} | ({"cursor": cursor} if cursor else {})
        data = client.get(f"/v1/workspaces/{place}/documents", params=params).json()["data"]
        seen += [document["id"] for document in data["items"]]
        sizes.append(len(data["items"]))
        cursor = data["next_cursor"]
        if cursor is None:
            break
    assert seen == in_order
    assert sizes == [2, 2, 1]
    whole = client.get(f"/v1/workspaces/{place}/documents?limit=5").json()["data"]
    assert (len(whole["items"]), whole["next_cursor"]) == (5, None)


@pytest.mark.parametrize(
    "query",
    ["cursor=x", "cursor=%00", "cursor=2026-01-01_x", "cursor=x_" + "0" * 26,
     "cursor=2026-01-01T00:00:00Z_%00", "cursor=0001-01-01T00:00:00_" + "0" * 26, "limit=0", "limit=101"],
)  # fmt: skip
def test_wrong_list_input(client: TestClient, place: str, query: str) -> None:
    assert client.get(f"/v1/workspaces/{place}/documents?{query}").status_code == 422


def test_too_many_uploads_at_once(client: TestClient, place: str) -> None:
    app: Any = client.app
    slots, app.state.upload_slots = app.state.upload_slots, asyncio.Semaphore(0)
    reply = upload(client, place, b"x")
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, "UNAVAILABLE")
    assert int(reply.headers["retry-after"]) > 0
    app.state.upload_slots = slots
    for _ in range(5):  # a refused file gives its place back
        assert upload(client, place, b"\x00").status_code == 415
    assert upload(client, place, b"x").status_code == 202


HALF = {"type": "http.request", "body": b"half", "more_body": True}


def send_by_hand(client: TestClient, place: str, receive: Callable[[], Any]) -> bytes:
    """An upload whose pieces arrive when the test says so. Returns the reply's body."""
    sent = b""

    async def send(message: Any) -> None:
        nonlocal sent
        sent += message.get("body", b"")

    path = f"/v1/workspaces/{place}/documents"
    headers = {"x-file-name": "secret.txt", "authorization": client.headers["authorization"]}
    scope = {
        "type": "http", "method": "POST", "path": path, "raw_path": path.encode(),
        "query_string": b"", "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
        "app": client.app,
    }  # fmt: skip
    assert client.portal is not None
    client.portal.call(client.app, scope, receive, send)
    return sent


def test_the_route_has_the_time_limit(
    client: TestClient, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("casedesk.http.documents.UPLOAD_SECONDS", 0.1)
    left = 200

    async def receive() -> Any:
        nonlocal left
        left -= 1
        await asyncio.sleep(0.01)
        return HALF | {"more_body": left > 0}

    assert b"took too long" in send_by_hand(client, place, receive)


async def test_two_at_the_same_moment_leave_one_audit_row(
    address: Callable[[str], str], db: psycopg.Connection, place: str
) -> None:
    async def file() -> AsyncIterator[bytes]:
        yield b"Same"

    async with open_pool(address("api")) as pool:
        uploader = Uploader(pool, Extractor(), max_bytes=100)
        info = FileInfo(name="a.txt")
        added = await asyncio.gather(*(uploader.add(place, "ann", info, file()) for _ in range(4)))
    assert sorted(is_new for _, is_new in added) == [False, False, False, True]
    rows = db.execute("SELECT 1 FROM app.audit_log WHERE workspace_id = %s", (place,)).fetchall()
    assert len(rows) == 1


async def test_a_slow_upload_is_cut_off() -> None:
    async def drip() -> AsyncIterator[bytes]:
        for _ in range(200):
            yield b"x"
            await asyncio.sleep(0.01)

    started = time.monotonic()
    with pytest.raises(AppError) as caught:
        async for _ in in_time(drip(), 0.1):
            pass
    assert caught.value.code == "VALIDATION_ERROR"
    assert time.monotonic() - started < 1


def test_no_names_in_the_log_and_a_broken_off_upload_is_not_our_error(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("debug", stream)
    id = upload(client, place, b"secret text", "secret.txt").json()["data"]["id"]
    wait_until_done(client, place, id)

    messages = iter([HALF, {"type": "http.disconnect"}])

    async def receive() -> Any:
        return next(messages)

    send_by_hand(client, place, receive)
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    last = [line for line in lines if line["event"] == "request"][-1]
    assert (last["level"], last["code"]) == ("info", "VALIDATION_ERROR")
    assert db.execute("SELECT count(*) FROM app.documents").fetchone() == (1,)
    assert "secret" not in stream.getvalue()
