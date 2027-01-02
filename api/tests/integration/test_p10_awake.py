"""The web app asks whether the API is awake, in a way that ad blockers let through."""

import io
import logging
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.http.app import create_app
from casedesk.log import setup_logging

WEB = Path(__file__).parents[3] / "web"


def test_it_answers_without_a_token_a_database_or_a_log_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("info", stream)
    # Not started, so there is no database.
    client = TestClient(create_app(load_settings({"DATABASE_URL": "postgresql://not-used"})))
    reply = client.get("/awake", headers={"origin": "http://localhost:3000"})
    assert (reply.status_code, reply.json()["data"]) == (200, {"status": "ok"})
    assert reply.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert '"request"' not in stream.getvalue()


def test_the_web_app_never_asks_the_address_that_is_blocked() -> None:
    """EasyPrivacy, a list that many ad blockers use, has the rule ||onrender.com/health."""
    for folder in ("app", "components", "lib"):
        for file in (WEB / folder).rglob("*.ts*"):
            if "generated" in file.parts:
                continue
            text = file.read_text()
            assert "healthLive" not in text, file
            assert "/health" not in text, file


def test_it_says_which_version_it_is() -> None:
    def asked(**more: str) -> str | None:
        settings = load_settings({"DATABASE_URL": "postgresql://not-used", **more})
        return TestClient(create_app(settings)).get("/awake").headers.get("x-version")

    assert asked(CASE_COMMIT="7d2318109e8f9c18466112fb0dedc3c0578350b2") == "7d23181"
    assert asked() is None
