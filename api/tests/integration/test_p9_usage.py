"""What the owner sees about use: the totals match the rows, and nobody else sees them."""

import json
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.cli import seed_samples
from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.db.search import Pool
from casedesk.db.usage import Meter
from casedesk.evals.answers import Asked, run
from casedesk.http.app import create_app
from casedesk.llm.fake import NOTHING_FOUND, FakeEmbedder, FakeModel, Reply, cited
from tests.key_server import Signer, serve

SIGNER = Signer()
TEXT = "The left engine oil pressure dropped to 9 before the landing."
OIL = cited("S1", "engine oil pressure dropped to 9", "The oil pressure fell to 9.")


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
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        yield pool


@pytest.fixture
def client(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection
) -> Iterator[TestClient]:
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app) as client:
        client.headers["authorization"] = f"Bearer {SIGNER.token('ann')}"
        yield client


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    """Ann owns it. It holds one document."""
    id, document, passage = new_id(), new_id(), new_id()
    db.execute("INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, 'C', true)", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'ann', 'owner')", (id,))
    db.execute(
        "INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count, char_count,"
        " status, uploaded_by) VALUES (%s, %s, 'R', sha256('r'), 'text/plain', 1, 99, 'ready', 'u')",
        (document, id),
    )
    db.execute("INSERT INTO app.pages VALUES (%s, 1, 0, %s)", (document, TEXT))
    db.execute(
        "INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page, start_offset,"
        " end_offset, text, term_count) VALUES (%s, %s, %s, 0, 1, 0, %s, %s, 5)",
        (passage, id, document, len(TEXT), TEXT),
    )
    db.execute(
        "INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf)"
        " SELECT %s, lexeme, %s, cardinality(positions) FROM unnest(to_tsvector('english', %s))",
        (id, passage, TEXT),
    )
    return id


def call(
    db: psycopg.Connection,
    place: str,
    request: str,
    kind: str = "answer",
    *,
    used: tuple[int, int] = (1000, 100),
    price: str = "0.00013",
    took: int = 1000,
    first: int | None = None,
    ago: timedelta = timedelta(),
) -> None:
    db.execute(
        "INSERT INTO app.usage_events (id, workspace_id, user_id, request_id, kind, model,"
        " input_tokens, output_tokens, neurons, list_price_usd, latency_ms, first_sentence_ms,"
        " created_at) VALUES (%s, %s, 'bo', %s, %s, 'm', %s, %s, 12, %s, %s, %s, %s)",
        (new_id(), place, request, kind, *used, price, took, first, datetime.now(UTC) - ago),
    )


def usage(client: TestClient, place: str) -> dict[str, Any]:
    reply = client.get(f"/v1/workspaces/{place}/usage")
    assert reply.status_code == 200
    data: dict[str, Any] = reply.json()["data"]
    return data


def test_nothing_used_yet(client: TestClient, db: psycopg.Connection, place: str) -> None:
    db.execute("UPDATE app.workspaces SET daily_neurons = 700 WHERE id = %s", (place,))
    found = usage(client, place)
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    resets = datetime.fromisoformat(found.pop("resets_at"))
    assert resets - midnight == timedelta(days=1)
    assert found == {
        "today_neurons": 0,
        "daily_neurons": 700,
        "days": 30,
        "calls": 0,
        "answers": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "list_price_usd": 0,
        "spent_usd": 0,
        "first_sentence": None,
        "whole_answer": None,
    }


def test_the_totals_match_the_rows(client: TestClient, db: psycopg.Connection, place: str) -> None:
    call(db, place, "r1")
    call(db, place, "r1", "embed", used=(17, 0), price="0.0000002")
    call(db, place, "r2", used=(3000, 50), price="0.0004")
    call(db, place, "r3", "choose", used=(200, 20), price="0.00002")
    other = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Other')", (other,))
    call(db, other, "r4")
    call(db, place, "r5", ago=timedelta(days=31))
    found = usage(client, place)
    assert (found["calls"], found["answers"]) == (4, 2)
    assert (found["input_tokens"], found["output_tokens"]) == (4217, 170)
    assert found["list_price_usd"] == pytest.approx(0.0005502)
    assert found["spent_usd"] == 0


def test_today_is_this_workspaces_own_day(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    for scope, ago, neurons in ((place, 1, 500), (place, 0, 40), ("app", 0, 900)):
        db.execute(
            "INSERT INTO app.usage_days VALUES (%s, (now() AT TIME ZONE 'utc')::date - %s, %s)",
            (scope, ago, neurons),
        )
    assert usage(client, place)["today_neurons"] == 40


def test_median_and_slowest(client: TestClient, db: psycopg.Connection, place: str) -> None:
    for n in range(1, 22):  # 1 to 21 seconds, so the middle is 11 and 95% are within 20
        call(db, place, f"r{n}", took=n * 1000, first=n * 100)
    found = usage(client, place)
    assert found["whole_answer"] == {"median_ms": 11_000, "p95_ms": 20_000}
    assert found["first_sentence"] == {"median_ms": 1100, "p95_ms": 2000}


def test_an_answers_time_starts_with_its_first_call(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    """Not only the writing: the search and the assistant's choices before it count too."""
    call(db, place, "r1", "embed", took=500, ago=timedelta(seconds=10))
    call(db, place, "r1", took=3000)
    call(db, place, "alone", "embed", took=60_000)  # a search, so it isn't an answer
    median = usage(client, place)["whole_answer"]["median_ms"]
    assert median == pytest.approx(10_500, abs=100)


def test_an_answer_that_broke_off_has_no_time(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    """The reader left, or the model failed. It would make the others look faster."""
    call(db, place, "r1", took=4000)
    call(db, place, "r2", took=10, used=(0, 0), price="0")
    found = usage(client, place)
    assert found["answers"] == 2
    assert found["whole_answer"]["median_ms"] == 4000
    assert found["first_sentence"] is None


def script(client: TestClient, *turns: Any) -> None:
    state: Any = client.app.state  # type: ignore[attr-defined]
    state.chat = FakeModel(turns)


def ask(client: TestClient, place: str, **more: str) -> httpx2.Response:
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/answers", json={"question": "engine oil", **more}
    )
    assert "event: done" in reply.text
    return reply


@pytest.mark.parametrize("mode", ["documents", "assistant"])
def test_a_real_answer(client: TestClient, db: psycopg.Connection, place: str, mode: str) -> None:
    written = Reply(OIL)
    script(client, *([None] if mode == "assistant" else []), written)
    ask(client, place, mode=mode)
    found = usage(client, place)
    assert found["answers"] == 1
    assert found["output_tokens"] > 0
    assert 0 <= found["first_sentence"]["median_ms"] < 5000
    assert 0 <= found["whole_answer"]["median_ms"] < 5000
    rows = db.execute(
        "SELECT kind FROM app.usage_events WHERE workspace_id = %s AND first_sentence_ms >= 0",
        (place,),
    ).fetchall()
    assert rows == [("answer",)]


def test_without_a_sentence_there_is_no_first_one(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    script(client, Reply(NOTHING_FOUND))
    ask(client, place)
    found = usage(client, place)
    assert found["first_sentence"] is None
    assert found["whole_answer"]


def test_a_saved_answer_is_not_a_new_one(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    script(client, Reply(OIL))
    ask(client, place)
    before = usage(client, place)
    assert '"cached":true' in ask(client, place).text.replace(" ", "")
    assert usage(client, place) == before


async def test_answers_from_the_command_line_are_told_apart(
    client: TestClient, pool: Pool, db: psycopg.Connection, place: str, tmp_path: Path
) -> None:
    """One command asks many questions. Each has its own time."""
    meter = Meter(pool, 9000, place, "cli", new_id())
    file = tmp_path / "questions.json"
    file.write_text(json.dumps(["engine oil", "oil pressure"]))
    replies = FakeModel([Reply(OIL)] * 4)
    embedder, model = meter.embedder(FakeEmbedder()), meter.chat(replies)
    await seed_samples(pool, embedder, model, file, None, place)
    asked = [Asked(id=f"q{n}", kind="answerable", question=f"oil pressure {n}") for n in (1, 2)]
    assert await run(pool, embedder, model, place, asked, tmp_path, most_neurons=1000)
    requests = db.execute(
        "SELECT request_id, array_agg(kind ORDER BY kind), max(first_sentence_ms) >= 0"
        " FROM app.usage_events WHERE workspace_id = %s GROUP BY 1",
        (place,),
    ).fetchall()
    assert [row[1:] for row in requests] == [(["answer", "embed"], True)] * 4


@pytest.mark.parametrize(
    ("user", "visitor", "status"), [("bo", False, 403), ("carol", False, 403), ("vic", True, 403)]
)
def test_only_owners(
    client: TestClient, db: psycopg.Connection, place: str, user: str, visitor: bool, status: int
) -> None:
    db.execute("INSERT INTO app.memberships VALUES (%s, 'bo', 'viewer')", (place,))
    reply = client.get(
        f"/v1/workspaces/{place}/usage",
        headers={"authorization": f"Bearer {SIGNER.token(user, visitor=visitor)}"},
    )
    assert reply.status_code == status
    assert "neurons" not in reply.text
