"""The smoke test itself, tried on a stand-in for the live app that can be broken."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from casedesk import smoke

WEB = "https://web.example"
API = "https://api.example"
ORIGINAL = "https://reports.example/a.pdf"
TEXT = "The valve was open."
CITED = {
    "document_id": "d",
    "page": 2,
    "start_offset": 104,
    "end_offset": 113,
    "quote": "valve was",
    "original_url": f"{ORIGINAL}#page=2",
}


def events(*sent: tuple[str, object]) -> str:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in sent)


def answer(*, cached: bool, **cited: object) -> str:
    return events(
        ("status", {"step": "searching"}),
        ("sentence", {"citations": [CITED | cited], "live_citations": []}),
        ("done", {"status": "answered", "cached": cached}),
    )


class App:
    """Everything works, until a test changes a reply. A reply is a status and a body."""

    def __init__(self) -> None:
        self.web_version = self.api_version = "abc1234"
        self.asleep = 0  # how often it gives no answer first
        self.database_asleep = 0  # how often it is not ready first
        self.ready_answer = answer(cached=True)
        self.not_found = events(("done", {"status": "not_found", "cached": True}))
        self.new_answers = [answer(cached=False)]
        self.replies: dict[str, tuple[int, Any]] = {
            "GET /": (200, "<html>"),
            "GET /awake": (200, {"status": "ok"}),
            "GET /ready": (200, {"status": "ok"}),
            "POST /api/auth/sign-in/anonymous": (200, "{}"),
            "GET /api/auth/token": (200, '{"token": "t"}'),
            "POST /api/auth/sign-out": (200, "{}"),
            "GET /v1/workspaces": (200, [{"id": "s", "is_sample": True}]),
            "GET /v1/workspaces/s/documents": (
                200,
                {"items": [{"status": "ready", "source_url": ORIGINAL}]},
            ),
            "POST /v1/workspaces/s/search": (200, {"passages": [{}], "degraded": False}),
            "GET /v1/workspaces/s/documents/d/pages/2": (200, {"start_offset": 100, "text": TEXT}),
            "GET /a.pdf": (206, "%PDF"),
        }
        self.asked: list[str] = []
        self.paths: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = f"{request.method} {request.url.path}"
        self.paths.append(path)
        if request.url.host == "api.example" and self.asleep:
            self.asleep -= 1
            raise httpx2.ConnectTimeout("asleep")
        if "/v1/" in path:
            assert request.headers["authorization"] == "Bearer t"
        else:
            assert "authorization" not in request.headers
        if path == "POST /v1/workspaces/s/answers":
            return self._answer(json.loads(request.content)["question"])
        status, body = self.replies[path]
        if path == "GET /ready" and self.database_asleep:
            self.database_asleep -= 1
            status = 503
        headers = {}
        if path == "GET /":
            headers["content-security-policy"] = f"default-src 'none'; connect-src 'self' {API}"
            headers["x-version"] = self.web_version
        if path == "GET /awake":
            headers["x-version"] = self.api_version
        if not isinstance(body, str):
            body = json.dumps({"ok": True, "data": body})
        return httpx2.Response(status, text=body, headers=headers)

    def _answer(self, question: str) -> httpx2.Response:
        if question == smoke.READY:
            return httpx2.Response(200, text=self.ready_answer)
        if question == smoke.NOT_IN_THERE:
            return httpx2.Response(200, text=self.not_found)
        self.asked.append(question)
        return httpx2.Response(
            200, text=self.new_answers[min(len(self.asked), len(self.new_answers)) - 1]
        )


def run(app: App, capsys: pytest.CaptureFixture[str]) -> tuple[bool, str]:
    client = httpx2.Client(transport=httpx2.MockTransport(app))
    passed = smoke.run(WEB, client, pause=lambda _: None)
    return passed, capsys.readouterr().out


def test_an_app_that_works(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    passed, said = run(app, capsys)
    assert passed, said
    assert "FAILED" not in said
    assert len(app.asked) == 1  # only one question costs anything
    assert app.paths[-1] == "POST /api/auth/sign-out"


def change(path: str, status: int, body: object) -> Callable[[App], None]:
    return lambda app: app.replies.update({path: (status, body)})


def put(name: str, value: object) -> Callable[[App], None]:
    return lambda app: setattr(app, name, value)


def tell_no_versions(app: App) -> None:
    app.web_version = app.api_version = ""


NO_QUOTES = events(("done", {"status": "answered", "cached": False}))
BUSY = events(("error", {"code": "MODEL_BUSY", "message": "Busy."}))
DOCUMENTS = "GET /v1/workspaces/s/documents"


BROKEN: list[tuple[Callable[[App], None], str]] = [
    (change("GET /", 500, ""), "web app"),
    (change("GET /ready", 503, None), "database"),
    (put("web_version", "def5678"), "version"),
    (put("web_version", ""), "version"),
    (put("api_version", ""), "version"),
    (tell_no_versions, "version"),
    (change("POST /api/auth/sign-in/anonymous", 429, ""), "visitor"),
    (change("GET /api/auth/token", 401, "{}"), "visitor"),
    (change("GET /v1/workspaces", 401, None), "sample case"),
    (change("GET /v1/workspaces", 200, []), "sample case"),
    (change(DOCUMENTS, 200, {"items": []}), "sample case"),
    (
        change(DOCUMENTS, 200, {"items": [{"status": "failed", "source_url": ORIGINAL}]}),
        "sample case",
    ),
    (put("ready_answer", answer(cached=False)), "ready answer"),
    (put("ready_answer", answer(cached=True, quote="valve is")), "ready answer"),
    (put("ready_answer", answer(cached=True, start_offset=105)), "ready answer"),
    (put("ready_answer", events(("status", {}))), "ready answer"),
    (put("not_found", answer(cached=True)), "nothing is made up"),
    (
        change("POST /v1/workspaces/s/search", 200, {"passages": [], "degraded": False}),
        "search",
    ),
    (
        change("POST /v1/workspaces/s/search", 200, {"passages": [{}], "degraded": True}),
        "search",
    ),
    (put("new_answers", [BUSY]), "new question"),
    (put("new_answers", [NO_QUOTES]), "new question"),
    (put("new_answers", [answer(cached=False, quote="made up")]), "new question"),
    (
        put("new_answers", [events(("done", {"status": "not_found", "cached": False}))]),
        "new question",
    ),
    (change("GET /a.pdf", 404, ""), "original"),
    (change("POST /api/auth/sign-out", 500, ""), "sign-out"),
]


@pytest.mark.parametrize(
    ("harm", "named"), BROKEN, ids=[f"{n}-{named}" for n, (_, named) in enumerate(BROKEN)]
)
def test_what_is_broken_is_named(
    harm: Callable[[App], None], named: str, capsys: pytest.CaptureFixture[str]
) -> None:
    app = App()
    harm(app)
    passed, said = run(app, capsys)
    assert not passed
    failed = [line for line in said.splitlines() if line.startswith("FAILED")]
    assert len(failed) == 1, said
    assert named in failed[0]


def test_it_waits_for_a_sleeping_server(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    app.asleep = 5
    assert run(app, capsys)[0]


def test_it_waits_for_a_sleeping_database(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    app.database_asleep = 2
    assert run(app, capsys)[0]


def test_it_does_not_wait_for_ever(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    app.asleep = 10_000
    passed, said = run(app, capsys)
    assert not passed
    assert "FAILED  the API wakes up" in said


def test_a_busy_model_gets_a_second_chance(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    app.new_answers = [BUSY, answer(cached=False)]
    assert run(app, capsys)[0]
    assert app.asked[0] == app.asked[1]


def test_it_passes_on_the_reason_of_a_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    app = App()
    refusal = json.dumps({"ok": False, "data": None, "error": {"code": "BUDGET_EXCEEDED"}})
    app.replies["POST /v1/workspaces/s/search"] = (429, refusal)
    passed, said = run(app, capsys)
    assert not passed
    assert "BUDGET_EXCEEDED" in said


def test_a_question_asked_already_today_does_not_count_as_new(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = App()
    app.new_answers = [answer(cached=True), answer(cached=False)]
    passed, said = run(app, capsys)
    assert passed
    assert len(set(app.asked)) == 2
    app = App()
    app.new_answers = [answer(cached=True)]  # all of them
    passed, said = run(app, capsys)
    assert passed
    assert "the model was not tried" in said


def test_a_publisher_that_keeps_machines_out_is_not_a_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = App()
    app.replies["GET /a.pdf"] = (403, "")
    passed, said = run(app, capsys)
    assert passed
    assert "can't tell" in said
