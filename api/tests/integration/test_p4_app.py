import io
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import psycopg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict
from starlette.testclient import TestClient

from casedesk.config import Settings, load_settings
from casedesk.core.envelope import Envelope, success
from casedesk.core.errors import MESSAGES, AppError
from casedesk.http.app import SCHEMA, RequestId, create_app
from casedesk.intake.extract import FileRefused
from casedesk.llm.client import ModelBusy, ModelError
from casedesk.log import setup_logging

PRIVATE = "the pilot's private words"


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    limit: int = 5


def raising(error: Exception) -> Callable[[], None]:
    def route() -> None:
        raise error

    return route


def add_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/v1/things")

    @router.post("/{thing}/ask")
    async def ask(thing: str, body: Question, request_id: RequestId) -> Envelope[str]:
        return success(thing, request_id)

    errors: dict[str, Exception] = {
        "crash": RuntimeError(PRIVATE),
        "refused": AppError("CONFLICT", "It is already there."),
        "wait": AppError("RATE_LIMITED", retry_after=30),
        "busy": ModelBusy(),
        "model": ModelError(),
        "file": FileRefused("NO_TEXT"),
        "pool": PoolTimeout(PRIVATE),
        "database": psycopg.OperationalError(PRIVATE),
        "sql": psycopg.errors.UndefinedTable(PRIVATE),
        "http": HTTPException(400, PRIVATE),
        "odd": HTTPException(418, PRIVATE),
        "teapot": HTTPException(599, PRIVATE),
    }
    for name, error in errors.items():
        router.add_api_route(f"/{name}", raising(error))

    @router.get("/halfway")
    async def halfway() -> StreamingResponse:
        async def pieces() -> AsyncIterator[str]:
            yield "first"
            raise RuntimeError(PRIVATE)

        return StreamingResponse(pieces())

    app.include_router(router)


@pytest.fixture
def settings(address: Callable[[str], str]) -> Settings:
    return load_settings({"DATABASE_URL": address("api"), "CASE_ENV": "test"})


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    add_routes(app)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def logged() -> Iterator[Callable[[], list[dict[str, Any]]]]:
    root = logging.getLogger()
    before = root.handlers[:], root.level
    stream = io.StringIO()
    setup_logging("info", stream)
    yield lambda: [
        line
        for line in map(json.loads, stream.getvalue().splitlines())
        if line["logger"].startswith("casedesk")
    ]
    root.handlers[:], root.level = before


def test_health(client: TestClient) -> None:
    reply = client.get("/health")
    assert reply.status_code == 200
    id = reply.headers["x-request-id"]
    assert len(id) == 26
    assert reply.json() == {"ok": True, "data": {"status": "ok"}, "error": None, "request_id": id}


def test_ready_when_the_database_answers(client: TestClient) -> None:
    assert client.get("/ready").json()["data"] == {"status": "ok"}


@pytest.mark.parametrize(("version", "status"), [("0001", 503), (None, 503), ("9999", 200)])
def test_ready_needs_the_migrations_but_newer_ones_are_fine(
    client: TestClient, address: Callable[[str], str], version: str | None, status: int
) -> None:
    with psycopg.connect(address("migrator"), autocommit=True) as db:
        db.execute("DELETE FROM alembic_version")
        try:
            if version:
                db.execute("INSERT INTO alembic_version VALUES (%s)", (version,))
            reply = client.get("/ready")
        finally:
            db.execute("DELETE FROM alembic_version")
            db.execute("INSERT INTO alembic_version VALUES (%s)", (SCHEMA,))
    assert reply.status_code == status
    if status == 503:
        assert reply.json()["error"]["code"] == "UNAVAILABLE"


def test_the_app_knows_the_newest_migration() -> None:
    scripts = ScriptDirectory.from_config(Config(toml_file="pyproject.toml"))
    assert scripts.get_current_head() == SCHEMA


def test_ready_gives_up_after_a_second_and_health_does_not_need_the_database() -> None:
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, but never answers
        port = silent.getsockname()[1]
        settings = load_settings({"DATABASE_URL": f"postgresql://api:api@127.0.0.1:{port}/x"})
        with TestClient(create_app(settings)) as client:
            started = time.monotonic()
            reply = client.get("/ready")
            assert time.monotonic() - started < 2
            assert (reply.status_code, reply.json()["error"]["code"]) == (503, "UNAVAILABLE")
            assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("things/crash", 500, "INTERNAL_ERROR"),
        ("things/sql", 500, "INTERNAL_ERROR"),
        ("things/wait", 429, "RATE_LIMITED"),
        ("things/busy", 503, "MODEL_BUSY"),
        ("things/model", 502, "MODEL_ERROR"),
        ("things/file", 422, "NO_TEXT"),
        ("things/pool", 503, "UNAVAILABLE"),
        ("things/database", 503, "UNAVAILABLE"),
        ("things/http", 422, "VALIDATION_ERROR"),
        ("things/odd", 422, "VALIDATION_ERROR"),
        ("things/teapot", 500, "INTERNAL_ERROR"),
        ("nothing/here", 404, "NOT_FOUND"),
        ("things/x/ask", 404, "NOT_FOUND"),  # exists, but only for POST
        ("things/crash/", 404, "NOT_FOUND"),  # not a redirect
    ],
)
def test_every_failure_is_an_envelope(
    client: TestClient,
    logged: Callable[[], list[dict[str, Any]]],
    path: str,
    status: int,
    code: str,
) -> None:
    reply = client.get(f"/v1/{path}", follow_redirects=False)
    id = reply.headers["x-request-id"]
    assert reply.status_code == status
    assert reply.json() == {
        "ok": False,
        "data": None,
        "error": {"code": code, "message": MESSAGES[code], "details": None},  # type: ignore[index]
        "request_id": id,
    }
    [line] = logged()
    assert (line["event"], line["request_id"]) == ("request", id)
    assert (line["status"], line["code"]) == (status, code)
    assert PRIVATE not in json.dumps(line)


def test_own_message_and_when_to_try_again(client: TestClient) -> None:
    assert client.get("/v1/things/refused").json()["error"]["message"] == "It is already there."
    assert client.get("/v1/things/wait").headers["retry-after"] == "30"
    assert "retry-after" not in client.get("/v1/things/refused").headers


def test_wrong_input_says_where_but_does_not_repeat_it(client: TestClient) -> None:
    body = {"limit": PRIVATE, "extra": PRIVATE}
    reply = client.post("/v1/things/a/ask", json=body)
    assert reply.status_code == 422
    error = reply.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert [detail["field"] for detail in error["details"]] == [
        "body.question",
        "body.limit",
        "body.extra",
    ]
    assert PRIVATE not in reply.text


def test_many_mistakes_are_cut_short(client: TestClient) -> None:
    reply = client.post("/v1/things/a/ask", json={f"field{n}": 1 for n in range(500)})
    assert len(reply.json()["error"]["details"]) == 10


def test_broken_json(client: TestClient) -> None:
    reply = client.post(
        "/v1/things/a/ask", content="{", headers={"content-type": "application/json"}
    )
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "VALIDATION_ERROR"


def test_log_line_has_the_pattern_of_the_address_never_the_address(
    client: TestClient, logged: Callable[[], list[dict[str, Any]]]
) -> None:
    reply = client.post("/v1/things/secret-id/ask?q=secret-q", json={"question": PRIVATE})
    assert reply.json()["data"] == "secret-id"
    client.get("/secret-path")
    client.request("SECRET-METHOD", "/health")
    first, second, third = logged()
    assert first["route"] == "/v1/things/{thing}/ask"
    assert (first["method"], first["status"], first["level"]) == ("POST", 200, "info")
    assert 0 <= first["duration_ms"] < 5000
    assert "code" not in first
    assert second["route"] == "none"
    assert third["method"] == "OTHER"
    assert "secret" not in json.dumps([first, second, third]).lower()


def test_a_crash_is_logged_by_type_and_place(
    client: TestClient, logged: Callable[[], list[dict[str, Any]]]
) -> None:
    client.get("/v1/things/crash")
    client.get("/v1/things/refused")
    crash, refused = logged()
    assert (crash["level"], crash["error"]) == ("error", "RuntimeError")
    assert crash["error_at"].startswith("test_p4_app.py:")
    assert refused["level"] == "info"
    assert "error" not in refused


def test_a_crash_halfway_is_logged_and_adds_nothing_to_the_reply(
    client: TestClient, logged: Callable[[], list[dict[str, Any]]]
) -> None:
    assert client.get("/v1/things/halfway").text == "first"
    [line] = logged()
    assert (line["level"], line["status"], line["code"]) == ("error", 200, "INTERNAL_ERROR")


def test_a_failed_readiness_check_is_logged(
    client: TestClient, address: Callable[[str], str], logged: Callable[[], list[dict[str, Any]]]
) -> None:
    with psycopg.connect(address("migrator"), autocommit=True) as db:
        db.execute("UPDATE alembic_version SET version_num = '0001'")
        try:
            client.get("/ready")
        finally:
            db.execute("UPDATE alembic_version SET version_num = %s", (SCHEMA,))
    [line] = logged()
    assert (line["route"], line["level"], line["status"]) == ("/ready", "warning", 503)


def test_health_checks_do_not_fill_the_log(
    client: TestClient, logged: Callable[[], list[dict[str, Any]]]
) -> None:
    client.get("/health")
    client.get("/ready")
    assert logged() == []


def test_the_caller_cannot_choose_the_request_id(client: TestClient) -> None:
    reply = client.get("/health", headers={"x-request-id": "mine"})
    assert reply.headers["x-request-id"] != "mine"
    assert reply.headers["x-request-id"] != client.get("/health").headers["x-request-id"]


def test_every_route_answers_with_an_envelope(settings: Settings) -> None:
    api = create_app(settings).openapi()
    for path, methods in api["paths"].items():
        for method, operation in methods.items():
            content = operation["responses"]["200"]["content"]
            if path.endswith("/answers") and method == "post":
                assert list(content) == ["text/event-stream"]
                continue
            schema = content["application/json"]["schema"]
            assert "/Envelope" in schema.get("$ref", ""), (method, path)


def test_no_pages_that_describe_the_api(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_the_command_serves_until_stopped(address: Callable[[str], str]) -> None:
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    server = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "casedesk.cli", "serve", "--port", str(port)],
        env={"DATABASE_URL": address("api"), "PATH": os.environ["PATH"]},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=5) as reply:
                    assert json.load(reply)["ok"] is True
                    assert "server" not in reply.headers
                break
            except urllib.error.URLError:
                time.sleep(0.1)
        else:
            pytest.fail("the server didn't start")
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/secret?q=secret", timeout=5)
    finally:
        server.send_signal(signal.SIGTERM)
        out, err = server.communicate(timeout=10)
    lines = [json.loads(line) for line in out.splitlines()]  # nothing but JSON
    assert [line["route"] for line in lines if line["event"] == "request"] == ["none"]
    assert "uvicorn.access" not in {line["logger"] for line in lines}
    assert "secret" not in out
    assert err == ""
