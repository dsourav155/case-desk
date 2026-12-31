import io
import json
import logging
from collections.abc import Callable, Iterator, Sequence
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.search import search
from casedesk.http.app import create_app
from casedesk.llm.client import ModelBusy, Usage
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

SIGNER = Signer()
RUNWAY = "The runway was wet and the aircraft could not stop."
KITCHEN = "The kitchen was painted yellow."


class Embedder:
    """Says that every text means the same, and remembers what it was asked."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.asked: list[str] = []

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        self.asked += texts
        if self.error:
            raise self.error
        return [[1.0] + [0.0] * 1023 for _ in texts], Usage(1)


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
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app) as client:
        app.state.embedder = Embedder()
        client.headers["authorization"] = f"Bearer {SIGNER.token('ann')}"
        yield client


def make_place(db: psycopg.Connection) -> str:
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Case')", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'ann', 'viewer')", (id,))
    return id


def add(
    db: psycopg.Connection, place: str, name: str, text: str, mime: str = "application/pdf"
) -> tuple[str, str]:
    """A ready document whose only passage starts on page 3. Returns both ids."""
    document, passage = new_id(), new_id()
    db.execute(
        "INSERT INTO app.documents (id, workspace_id, name, source_url, sha256, mime, page_count,"
        " char_count, status, uploaded_by) VALUES (%s, %s, %s, 'https://example.org/a',"
        " sha256(%s), %s, 3, 99, 'ready', 'u')",
        (document, place, name, name.encode(), mime),
    )
    db.execute(
        "INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page, start_offset,"
        " end_offset, text, embedding, term_count) VALUES (%s, %s, %s, 0, 3, 7, %s, %s,"
        " (array_append(array_fill(0.1::real, ARRAY[1023]), 1::real))::vector, 5)",
        (passage, place, document, 7 + len(text), text),
    )
    db.execute(
        "INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf)"
        " SELECT %s, lexeme, %s, cardinality(positions) FROM unnest(to_tsvector('english', %s))",
        (place, passage, text),
    )
    return document, passage


def ask(client: TestClient, place: str, question: Any, **more: Any) -> httpx2.Response:
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/search", json={"question": question} | more
    )
    return reply


def test_the_best_passages_with_where_they_are(client: TestClient, db: psycopg.Connection) -> None:
    place = make_place(db)
    add(db, place, "Kitchen", KITCHEN)
    document, passage = add(db, place, "Landing", RUNWAY)
    reply = ask(client, place, "Why was the runway wet?")
    assert reply.status_code == 200
    data = reply.json()["data"]
    assert data["degraded"] is False
    assert [found["document_name"] for found in data["passages"]] == ["Landing", "Kitchen"]
    first, second = data["passages"]
    assert first["score"] > second["score"] > 0
    assert first | {"score": 0} == {
        "passage_id": passage,
        "document_id": document,
        "document_name": "Landing",
        "page": 3,
        "start_offset": 7,
        "end_offset": 7 + len(RUNWAY),
        "text": RUNWAY,
        "score": 0,
        "original_url": "https://example.org/a#page=3",
        "more_pages": [],
    }


def test_where_a_passage_goes_on(client: TestClient, db: psycopg.Connection) -> None:
    place = make_place(db)
    document, _ = add(db, place, "Landing", RUNWAY)
    end = 7 + len(RUNWAY)
    # Page 4 starts inside the passage. Page 5 starts right after it.
    for number, start in ((3, 0), (4, 15), (5, end)):
        db.execute("INSERT INTO app.pages VALUES (%s, %s, %s, 'x')", (document, number, start))
    [found] = ask(client, place, "Why was the runway wet?").json()["data"]["passages"]
    assert found["page"] == 3
    assert found["more_pages"] == [{"number": 4, "start_offset": 15}]


def test_only_words_while_the_model_is_not_available(
    client: TestClient, db: psycopg.Connection
) -> None:
    place = make_place(db)
    add(db, place, "Kitchen", KITCHEN)
    add(db, place, "Landing", RUNWAY)
    app: Any = client.app
    app.state.embedder = Embedder(ModelBusy())
    data = ask(client, place, "runway").json()["data"]
    assert data["degraded"] is True
    assert [found["document_name"] for found in data["passages"]] == ["Landing"]


def test_nothing_from_another_workspace(client: TestClient, db: psycopg.Connection) -> None:
    mine, theirs = make_place(db), new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Theirs')", (theirs,))
    add(db, theirs, "Landing", RUNWAY)
    assert ask(client, mine, "runway").json()["data"] == {"passages": [], "degraded": False}
    assert ask(client, theirs, "runway").status_code == 404


def test_the_limit(client: TestClient, db: psycopg.Connection) -> None:
    place = make_place(db)
    for n in range(12):
        add(db, place, f"Landing {n}", RUNWAY)
    sizes = [
        len(ask(client, place, "runway", **more).json()["data"]["passages"])
        for more in ({}, {"limit": 1}, {"limit": 20})
    ]
    assert sizes == [10, 1, 12]


def test_the_question_is_tidied_like_the_documents(
    client: TestClient, db: psycopg.Connection
) -> None:
    place = make_place(db)
    ask(client, place, "  cafe\u0301\u200b\x00 \n\t menu ")
    app: Any = client.app
    assert app.state.embedder.asked == ["caf\u00e9 menu"]


@pytest.mark.parametrize(
    "question", ["' OR 1=1 --", "%s %(x)s", "the of and", "?!", "🛬", "a" * 1000]
)
def test_odd_questions_are_just_questions(
    client: TestClient, db: psycopg.Connection, question: str
) -> None:
    assert ask(client, make_place(db), question).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": ""},
        {"question": " \n\u200b"},
        {"question": "\x00"},
        {"question": "\ud800"},
        {"question": "secret" * 200},
        {"question": 7},
        {"question": ["secret"]},
        {"question": "a", "limit": 0},
        {"question": "a", "limit": 21},
        {"question": "a", "workspace_id": "secret"},
    ],
)
def test_wrong_input(client: TestClient, db: psycopg.Connection, body: dict[str, Any]) -> None:
    # json.dumps, because the client itself refuses to send half a character.
    reply = client.post(
        f"/v1/workspaces/{make_place(db)}/search",
        content=json.dumps(body),
        headers={"content-type": "application/json"},
    )
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    assert "secret" not in reply.text


def test_the_question_is_not_accepted_in_the_address(
    client: TestClient, db: psycopg.Connection
) -> None:
    address = f"/v1/workspaces/{make_place(db)}/search?question=runway"
    assert client.get(address).status_code == 404
    assert client.post(address).status_code == 422


def test_neither_question_nor_text_is_logged(
    client: TestClient, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("debug", stream)
    place = make_place(db)
    add(db, place, "Landing", RUNWAY)
    app: Any = client.app
    for embedder in (Embedder(), Embedder(ModelBusy("runway"))):
        app.state.embedder = embedder
        assert len(ask(client, place, "runway").json()["data"]["passages"]) == 1
    assert '"search_without_meaning"' in stream.getvalue()
    assert "runway" not in stream.getvalue().lower()
    assert "Landing" not in stream.getvalue()


def test_a_document_deleted_during_the_search_is_left_out(
    client: TestClient, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = make_place(db)
    document, _ = add(db, place, "Landing", RUNWAY)
    add(db, place, "Kitchen", KITCHEN)

    async def then_delete(*args: Any, **kwargs: Any) -> Any:
        results = await search(*args, **kwargs)
        db.execute("DELETE FROM app.documents WHERE id = %s", (document,))
        return results

    monkeypatch.setattr("casedesk.http.search.search", then_delete)
    names = [p["document_name"] for p in ask(client, place, "runway").json()["data"]["passages"]]
    assert names == ["Kitchen"]
