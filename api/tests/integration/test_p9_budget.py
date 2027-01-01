"""No model is called before its cost is set aside, and nothing passes the day's limits."""

import ast
import asyncio
import json
import threading
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Sequence
from contextlib import aclosing
from decimal import Decimal
from pathlib import Path
from threading import Thread
from typing import Any

import anyio
import httpx2
import psycopg
import pytest
from starlette.testclient import TestClient

import casedesk
from casedesk.cli import seed_samples
from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.db.search import Pool
from casedesk.db.usage import Meter, settle
from casedesk.http.app import create_app
from casedesk.intake.worker import Worker
from casedesk.llm.client import (
    BudgetExceeded,
    Message,
    ModelBusy,
    ModelCutOff,
    ModelError,
    ToolCall,
    Usage,
)
from casedesk.llm.fake import NOTHING_FOUND, FakeEmbedder, FakeModel, Obey, Reply
from tests.key_server import Signer, serve

SIGNER = Signer()
ASK = [Message("user", "Why?")]
GEMMA = "@cf/google/gemma-4-26b-a4b-it"
LONG = 100_000  # tokens of output, which cost 2,728 neurons at gemma's price
TEXT = "The left engine oil pressure dropped to 9 before the landing."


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
def place(db: psycopg.Connection) -> str:
    return workspace(db, 2000)


@pytest.fixture
def client(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection
) -> Iterator[TestClient]:
    with TestClient(app(address, keys_url)) as client:
        client.headers["authorization"] = f"Bearer {SIGNER.token('ann')}"
        yield client


def app(address: Callable[[str], str], keys_url: str, **more: str) -> Any:
    settings = {"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url, **more}
    return create_app(load_settings(settings))


def workspace(db: psycopg.Connection, cap: int, *, sample: bool = True) -> str:
    id = new_id()
    db.execute(
        "INSERT INTO app.workspaces (id, name, is_sample, daily_neurons) VALUES (%s, 'C', %s, %s)",
        (id, sample, cap),
    )
    return id


def add(db: psycopg.Connection, place: str, status: str = "ready") -> str:
    id, passage = new_id(), new_id()
    db.execute(
        "INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count, char_count,"
        " status, uploaded_by) VALUES (%s, %s, 'Report', sha256(%s), 'text/plain', 1, 99, %s, 'bo')",
        (id, place, id.encode(), status),
    )
    db.execute("INSERT INTO app.pages VALUES (%s, 1, 0, %s)", (id, TEXT))
    if status == "ready":
        db.execute(
            "INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page, start_offset,"
            " end_offset, text, term_count) VALUES (%s, %s, %s, 0, 1, 0, %s, %s, 5)",
            (passage, place, id, len(TEXT), TEXT),
        )
        db.execute(
            "INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf)"
            " SELECT %s, lexeme, %s, cardinality(positions)"
            " FROM unnest(to_tsvector('english', %s))",
            (place, passage, TEXT),
        )
    return id


def counted(db: psycopg.Connection, scope: str = "app") -> int:
    row = db.execute("SELECT sum(neurons) FROM app.usage_days WHERE scope = %s", (scope,))
    return (row.fetchone() or [0])[0] or 0


def events(db: psycopg.Connection, place: str) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT kind, model, input_tokens, output_tokens, neurons FROM app.usage_events"
        " WHERE workspace_id = %s ORDER BY created_at, id",
        (place,),
    ).fetchall()


def meter(pool: Pool, place: str, cap: int = 9000) -> Meter:
    return Meter(pool, cap, place, "ann", "request")


class Model(FakeModel):
    """Ends as told. It remembers what was counted while it worked."""

    name = GEMMA

    def __init__(
        self,
        *,
        usage: Usage | None = None,
        error: BaseException | None = None,
        during: Callable[[], Any] = lambda: None,
    ) -> None:
        super().__init__([])
        self.usage, self.error, self.during = usage, error, during
        self.calls = 0

    async def stream(
        self, messages: Sequence[Message], max_tokens: int
    ) -> AsyncGenerator[str | Usage]:
        self.calls += 1
        self.during()
        if not isinstance(self.error, ModelError) or isinstance(self.error, ModelCutOff):
            yield "text"
        if self.usage:
            yield self.usage
        if self.error:
            raise self.error


async def read(chat: Any, most: int = 1200) -> list[Any]:
    async with aclosing(chat.stream(ASK, most)) as pieces:
        return [piece async for piece in pieces]


# --- Setting aside, and giving back ---


async def test_the_most_it_can_cost_is_set_aside_first(pool: Pool, db: psycopg.Connection) -> None:
    place = workspace(db, 9000)
    during: list[int] = []
    model = Model(
        usage=Usage(1000, 100), during=lambda: during.extend([counted(db), counted(db, place)])
    )
    await read(meter(pool, place).chat(model), LONG)
    # 2,728 for the output and a little for the input, twice, because the model may try again.
    assert during == [during[0]] * 2
    assert 2 * 2728 <= during[0] <= 2 * 2735
    # 9.091 for the input and 2.7273 for the output, rounded up.
    assert counted(db) == counted(db, place) == 12
    assert events(db, place) == [("answer", GEMMA, 1000, 100, 12)]


async def test_the_providers_own_count_is_used(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    await read(meter(pool, place).chat(Model(usage=Usage(1000, 100, 30.01))))
    assert counted(db) == counted(db, place) == 31


async def test_what_is_written_down(pool: Pool, db: psycopg.Connection, place: str) -> None:
    await read(meter(pool, place).chat(Model(usage=Usage(1000, 100, 30.01))))
    row = db.execute(
        "SELECT user_id, request_id, list_price_usd, latency_ms < 5000 FROM app.usage_events"
        " WHERE workspace_id = %s",
        (place,),
    ).fetchall()
    assert row == [("ann", "request", Decimal("0.00013"), True)]


@pytest.mark.parametrize(
    ("model", "tries"),
    [
        (Model(), 2),  # it didn't say what it used
        (Model(error=ModelError()), 2),
        (Model(error=ModelError(paid=1)), 1),
        (Model(error=ModelError(paid=0)), 0),
        (Model(error=ModelBusy()), 0),  # turned away, so nothing was used
        (Model(error=ModelBusy(paid=1)), 1),
        (Model(error=RuntimeError()), 1),  # a crash while it was writing
    ],
)
async def test_what_is_not_known_counts_as_used(
    pool: Pool, db: psycopg.Connection, place: str, model: Model, tries: int
) -> None:
    during: list[int] = []
    model.during = lambda: during.append(counted(db))
    try:
        await read(meter(pool, place).chat(model))
    except (ModelError, RuntimeError) as error:
        assert error is model.error
    assert counted(db) == counted(db, place) == during[0] * tries / 2
    assert len(events(db, place)) == (tries > 0)


async def test_a_lost_try_is_added(pool: Pool, db: psycopg.Connection, place: str) -> None:
    during: list[int] = []
    model = Model(usage=Usage(1, 1, 10, lost=1), during=lambda: during.append(counted(db)))
    await read(meter(pool, place).chat(model))
    assert counted(db) == 10 + during[0] / 2


async def test_an_answer_cut_short_costs_what_it_used(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    with pytest.raises(ModelCutOff):
        await read(meter(pool, place).chat(Model(usage=Usage(1, 1, 7), error=ModelCutOff())))
    assert counted(db) == 7


async def test_a_reader_who_leaves(pool: Pool, db: psycopg.Connection, place: str) -> None:
    """The model may have gone on, so one whole try counts."""
    during: list[int] = []
    model = Model(usage=Usage(1, 1, 7), during=lambda: during.append(counted(db)))
    async with aclosing(meter(pool, place).chat(model).stream(ASK, 1200)) as pieces:
        assert await anext(pieces) == "text"
    assert counted(db) == during[0] / 2


async def test_a_call_that_is_cancelled(pool: Pool, db: psycopg.Connection, place: str) -> None:
    class Slow(FakeEmbedder):
        async def embed(self, texts: Sequence[str]) -> Any:
            await asyncio.sleep(30)

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.3):
            await meter(pool, place).embedder(Slow()).embed(["x" * 1_500_000])
    until(lambda: len(events(db, place)) == 1)
    assert counted(db) == counted(db, place) > 1000


async def test_a_reader_who_hangs_up_cannot_stop_the_counting(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    """The web server cancels everything that is awaited after a reader has gone, again and again."""

    class Slow(FakeEmbedder):
        async def embed(self, texts: Sequence[str]) -> Any:
            await asyncio.sleep(30)

    with anyio.move_on_after(0.3):
        await meter(pool, place).embedder(Slow()).embed(["x"])
    for _ in range(100):
        if events(db, place):
            break
        await asyncio.sleep(0.02)
    assert [event[0] for event in events(db, place)] == ["embed"]


async def test_if_the_process_dies_all_of_it_stays(
    pool: Pool, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def dead(*_: Any, **__: Any) -> None:
        raise psycopg.OperationalError

    monkeypatch.setattr("casedesk.db.usage.settle", dead)
    during: list[int] = []
    model = Model(usage=Usage(1, 1, 7), during=lambda: during.append(counted(db)))
    assert await read(meter(pool, place).chat(model))  # the answer itself is not lost
    assert counted(db) == during[0]


async def test_choosing_and_embedding_count_too(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    models = meter(pool, place)
    chat = models.chat(FakeModel([ToolCall("search", "{}")]))
    assert (await chat.choose_tool(ASK, []))[0] == ToolCall("search", "{}")
    [vector], usage = await models.embedder(FakeEmbedder()).embed(["oil"])
    assert (len(vector), usage.input_tokens) == (1024, 1)
    assert [(kind, model) for kind, model, *_ in events(db, place)] == [
        ("choose", "fake"),
        ("embed", "@cf/baai/bge-m3"),
    ]
    assert counted(db) == sum(event[-1] for event in events(db, place)) == 2


# --- The limits ---


@pytest.mark.parametrize(("app_cap", "own_cap"), [(0, 2000), (2000, 0), (50, 2000), (2000, 50)])
async def test_over_either_limit_nothing_is_called_or_counted(
    pool: Pool, db: psycopg.Connection, app_cap: int, own_cap: int
) -> None:
    place = workspace(db, own_cap)
    model = Model(usage=Usage(1, 1))
    with pytest.raises(BudgetExceeded) as error:
        await read(meter(pool, place, app_cap).chat(model), 10_000)
    assert 0 < error.value.seconds <= 24 * 3600
    assert model.calls == 0
    assert counted(db) == counted(db, place) == 0


async def test_exactly_the_limit_is_allowed(pool: Pool, db: psycopg.Connection) -> None:
    during: list[int] = []
    place = workspace(db, 2000)
    await read(meter(pool, place).chat(Model(during=lambda: during.append(counted(db)))))
    db.execute("DELETE FROM app.usage_days")
    await read(meter(pool, place, during[0]).chat(Model()))
    db.execute("DELETE FROM app.usage_days")
    with pytest.raises(BudgetExceeded):
        await read(meter(pool, place, during[0] - 1).chat(Model()))


async def test_one_workspace_cannot_use_up_anothers(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    other = workspace(db, 2000)
    db.execute(
        "INSERT INTO app.usage_days VALUES (%s, (now() AT TIME ZONE 'utc')::date, 2000)", (place,)
    )
    with pytest.raises(BudgetExceeded):
        await read(meter(pool, place).chat(Model()))
    assert await read(meter(pool, other).chat(Model(usage=Usage(1, 1))))


@pytest.mark.parametrize("limited", ["app", "workspace"])
async def test_fifty_at_once_never_pass_the_limit(
    pool: Pool, db: psycopg.Connection, limited: str
) -> None:
    cap = 1000
    app_cap, place = (cap, workspace(db, 9000)) if limited == "app" else (9000, workspace(db, cap))
    scope = "app" if limited == "app" else place
    highest = 0

    def look() -> None:
        nonlocal highest
        highest = max(highest, counted(db, scope))

    async def one() -> bool:
        try:
            # It says nothing about its cost, so all of it stays counted.
            await read(meter(pool, place, app_cap).chat(Model(during=look)))
        except BudgetExceeded:
            return False
        return True

    went = await asyncio.gather(*(one() for _ in range(50)))
    each = counted(db, scope) // sum(went)
    assert 1 < sum(went) < 50
    assert sum(went) == cap // each
    assert highest <= cap
    assert counted(db) == counted(db, place)


async def test_each_day_starts_at_midnight_utc(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    db.execute(
        "INSERT INTO app.usage_days VALUES ('app', (now() AT TIME ZONE 'utc')::date - 1, 9000)"
    )
    await read(meter(pool, place).chat(Model(usage=Usage(1, 1, 5))))
    days = db.execute(
        "SELECT (now() AT TIME ZONE 'utc')::date - day, neurons FROM app.usage_days"
        " WHERE scope = 'app' ORDER BY day"
    ).fetchall()
    assert days == [(1, 9000), (0, 5)]


async def test_the_rest_goes_back_to_the_day_it_was_taken_from(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    """Otherwise a call at midnight would leave yesterday's rest in today's count."""
    for scope in ("app", place):
        for ago in (0, 1):
            db.execute(
                "INSERT INTO app.usage_days VALUES (%s, (now() AT TIME ZONE 'utc')::date - %s, 100)",
                (scope, ago),
            )
    row = db.execute("SELECT (now() AT TIME ZONE 'utc')::date - 1").fetchone()
    assert row
    async with pool.connection() as connection:
        await settle(connection, place, row[0], 50, 5)
    days = db.execute("SELECT neurons FROM app.usage_days ORDER BY day, scope").fetchall()
    assert days == [(55,), (55,), (100,), (100,)]


# --- Every way to a model ---

SOURCE = Path(casedesk.__file__).parent


def test_only_these_places_hold_a_model_that_is_not_counted() -> None:
    """Anything else has to go through a meter."""
    found = set()
    for file in SOURCE.rglob("*.py"):
        name = file.relative_to(SOURCE).as_posix()
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Attribute) and node.attr in ("chat", "embedder"):
                owner = ast.unparse(node.value)
                if owner.endswith("state"):
                    found.add((name, node.attr))
            if isinstance(node, ast.Name) and node.id in (
                "open_chat", "open_embedder", "OpenAIChat", "OpenAIEmbedder", "FakeModel",
                "FakeEmbedder",
            ):  # fmt: skip
                found.add((name, node.id))
    outside = {(file, name) for file, name in found if not file.startswith("llm/")}
    assert outside == {
        ("http/app.py", "chat"),
        ("http/app.py", "embedder"),
        ("http/app.py", "open_chat"),
        ("http/app.py", "open_embedder"),
        ("http/models.py", "chat"),
        ("http/models.py", "embedder"),
        ("cli.py", "open_chat"),
        ("cli.py", "open_embedder"),
    }


class CountingModel(FakeModel):
    def __init__(self, *turns: Any) -> None:
        super().__init__(turns)
        self.kinds: list[str] = []

    async def stream(self, messages: Any, max_tokens: int) -> Any:
        self.kinds.append("answer")
        async for piece in super().stream(messages, max_tokens):
            yield piece

    async def choose_tool(self, messages: Any, tools: Any) -> Any:
        self.kinds.append("choose")
        return await super().choose_tool(messages, tools)


class CountingEmbedder(FakeEmbedder):
    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> Any:
        self.calls += 1
        return await super().embed(texts)


def ask(client: TestClient, place: str, mode: str = "documents", user: str = "") -> httpx2.Response:
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/answers",
        json={"question": "engine", "mode": mode},
        headers={"authorization": f"Bearer {SIGNER.token(user)}"} if user else {},
    )
    return reply


def use(client: TestClient, *turns: Any) -> tuple[CountingModel, CountingEmbedder]:
    state: Any = client.app.state  # type: ignore[attr-defined]
    state.chat, state.embedder = CountingModel(*turns), CountingEmbedder()
    return state.chat, state.embedder


@pytest.mark.parametrize("way", ["search", "documents", "assistant"])
def test_every_call_of_a_request_is_counted(
    client: TestClient, db: psycopg.Connection, place: str, way: str
) -> None:
    add(db, place)
    look = ToolCall("search_documents", '{"query": "oil"}')
    turns = [look, None, Reply(NOTHING_FOUND)] if way == "assistant" else [Reply(NOTHING_FOUND)]
    model, embedder = use(client, *turns)
    if way == "search":
        assert client.post(f"/v1/workspaces/{place}/search", json={"question": "x"}).is_success
    else:
        reply = ask(client, place, way)
        assert "event: done" in reply.text
    kinds = [kind for kind, *_ in events(db, place)]
    assert sorted(kinds) == sorted(model.kinds + ["embed"] * embedder.calls)
    assert embedder.calls == (2 if way == "assistant" else 1)
    assert counted(db) == counted(db, place) == sum(event[-1] for event in events(db, place))
    who = db.execute(
        "SELECT DISTINCT user_id, length(request_id) FROM app.usage_events WHERE workspace_id = %s",
        (place,),
    )
    assert who.fetchall() == [("ann", 26)]


async def test_reading_a_document_in_is_counted(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    document = add(db, place, "processing")
    assert await Worker(pool, FakeEmbedder()).run_once()
    assert [kind for kind, *_ in events(db, place)] == ["embed"]
    who = db.execute(
        "SELECT user_id, request_id FROM app.usage_events WHERE workspace_id = %s", (place,)
    )
    user, request_id = who.fetchone() or ("", "")
    assert user == "intake"
    assert request_id != document  # or it would be left when the document is deleted


# --- When the day's allowance is used up ---


def use_up(db: psycopg.Connection, scope: str, neurons: int) -> None:
    db.execute(
        "INSERT INTO app.usage_days VALUES (%s, (now() AT TIME ZONE 'utc')::date, %s)",
        (scope, neurons),
    )


@pytest.mark.parametrize("mode", ["documents", "assistant"])
@pytest.mark.parametrize("scope", ["app", "workspace"])
def test_asking_is_refused_until_the_next_day(
    client: TestClient, db: psycopg.Connection, place: str, scope: str, mode: str
) -> None:
    add(db, place)
    model, embedder = use(client, Obey())
    use_up(db, "app" if scope == "app" else place, 8990 if scope == "app" else 1990)
    reply = ask(client, place, mode)
    assert reply.status_code == 429
    assert reply.json()["error"]["code"] == "BUDGET_EXCEEDED"
    assert 0 < int(reply.headers["retry-after"]) <= 24 * 3600
    assert (model.kinds, embedder.calls, events(db, place)) == ([], 0, [])


def test_being_refused_is_not_held_against_anyone(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    add(db, place)
    use(client, Reply(NOTHING_FOUND))
    use_up(db, place, 2000)
    assert {ask(client, place).status_code for _ in range(8)} == {429}
    db.execute("DELETE FROM app.usage_days")
    assert ask(client, place).status_code == 200


def test_if_it_runs_out_on_the_way_the_answer_says_so(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    add(db, place)

    class Spends(CountingModel):
        async def choose_tool(self, messages: Any, tools: Any) -> Any:
            db.execute("UPDATE app.usage_days SET neurons = 2000 WHERE scope = %s", (place,))
            return await super().choose_tool(messages, tools)

    state: Any = client.app.state  # type: ignore[attr-defined]
    state.chat = Spends(None)
    reply = ask(client, place, "assistant")
    assert "event: error" in reply.text
    assert "BUDGET_EXCEEDED" in reply.text


def test_paused_by_the_operator(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection, place: str
) -> None:
    """Asking stops. Searching by words and reading go on."""
    document = add(db, place)
    with TestClient(app(address, keys_url, CASE_APP_DAILY_NEURONS="0")) as client:
        client.headers["authorization"] = f"Bearer {SIGNER.token('ann')}"
        model, embedder = use(client)
        assert ask(client, place).json()["error"]["code"] == "BUDGET_EXCEEDED"
        found = client.post(f"/v1/workspaces/{place}/search", json={"question": "engine"})
        assert found.status_code == 200
        assert len(found.json()["data"]["passages"]) == 1
        assert found.json()["data"]["degraded"] is True
        assert client.get(f"/v1/workspaces/{place}/documents/{document}/pages/1").is_success
        assert (model.kinds, embedder.calls) == ([], 0)


async def test_a_ready_question_still_works(
    client: TestClient, pool: Pool, db: psycopg.Connection, place: str, tmp_path: Path
) -> None:
    add(db, place)
    file = tmp_path / "questions.json"
    file.write_text('["engine"]')
    line = json.dumps(
        {"c": [{"id": "S1", "q": "oil pressure dropped to 9"}], "s": "It dropped to 9."}
    )
    assert await seed_samples(pool, FakeEmbedder(), FakeModel([Reply(line)]), file, None, place)
    model, _ = use(client)
    use_up(db, "app", 9000)
    assert "It dropped to 9." in ask(client, place).text
    assert model.kinds == []


async def test_a_document_waits_for_the_next_day(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    document = add(db, place, "processing")
    use_up(db, place, 2000)
    embedder = CountingEmbedder()
    worker = Worker(pool, embedder)
    assert await worker.run_once()
    assert not await worker.run_once()  # not again and again
    state = "SELECT status, error_code, attempts FROM app.documents WHERE id = %s"
    assert db.execute(state, (document,)).fetchone() == ("processing", "BUDGET_EXCEEDED", 0)
    until_midnight = db.execute(
        "SELECT extract(epoch FROM lease_until"
        " - (((now() AT TIME ZONE 'utc')::date + 1)::timestamp AT TIME ZONE 'utc')) BETWEEN 0 AND 3"
        " FROM app.documents WHERE id = %s",
        (document,),
    ).fetchone()
    assert until_midnight == (True,)
    assert embedder.calls == 0
    # The next day.
    db.execute("DELETE FROM app.usage_days")
    db.execute("UPDATE app.documents SET lease_until = now() WHERE id = %s", (document,))
    assert await worker.run_once()
    assert db.execute(state, (document,)).fetchone() == ("ready", None, 1)


async def test_the_app_limit_reaches_the_worker(
    pool: Pool, db: psycopg.Connection, place: str
) -> None:
    add(db, place, "processing")
    embedder = CountingEmbedder()
    assert await Worker(pool, embedder, app_cap=0).run_once()
    assert embedder.calls == 0


# --- One answer at a time ---


class Waits(FakeModel):
    """Writes nothing until it may."""

    def __init__(self) -> None:
        super().__init__([])
        self.may = threading.Event()
        self.writing = 0

    async def stream(self, messages: Any, max_tokens: int) -> Any:
        self.writing += 1
        while not self.may.is_set():  # noqa: ASYNC110  (set from another thread)
            await asyncio.sleep(0.01)
        yield NOTHING_FOUND


def until(true: Callable[[], bool], seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "took too long"
        time.sleep(0.02)


def test_one_answer_at_a_time_for_each_user(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("casedesk.http.answers.WAIT_FOR_THE_LAST", 0.3)
    add(db, place)
    state: Any = client.app.state  # type: ignore[attr-defined]
    state.chat = model = Waits()
    replies: list[httpx2.Response] = []
    first = Thread(target=lambda: replies.append(ask(client, place)))
    first.start()
    until(lambda: model.writing == 1)
    second = ask(client, place)
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "RATE_LIMITED"
    assert "last question" in second.json()["error"]["message"]
    assert int(second.headers["retry-after"]) > 0
    other = Thread(target=lambda: replies.append(ask(client, place, user="bo")))
    other.start()
    until(lambda: model.writing == 2)  # someone else isn't held up
    model.may.set()
    first.join(5)
    other.join(5)
    assert [reply.status_code for reply in replies] == [200, 200]
    assert ask(client, place).status_code == 200  # and now it is free again


def test_a_question_waits_a_moment_for_the_last_one(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    """Someone who asks something else in the middle of an answer has only just left it."""
    add(db, place)
    state: Any = client.app.state  # type: ignore[attr-defined]
    state.chat = model = Waits()
    replies: list[int] = []
    threads = [Thread(target=lambda: replies.append(ask(client, place).status_code)) for _ in "ab"]
    threads[0].start()
    until(lambda: model.writing == 1)
    threads[1].start()
    time.sleep(0.3)
    assert model.writing == 1
    model.may.set()
    for thread in threads:
        thread.join(5)
    assert replies == [200, 200]
