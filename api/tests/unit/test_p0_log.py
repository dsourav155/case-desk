import io
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest

from casedesk.log import setup_logging

SECRET = "the pilot forgot the checklist"  # noqa: S105 - stands in for private text


@pytest.fixture
def out() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    stream = io.StringIO()
    setup_logging("info", stream)
    yield stream
    root.handlers[:] = before
    root.setLevel(level)


def only_line(out: io.StringIO) -> dict[str, Any]:
    (line,) = out.getvalue().splitlines()
    record: dict[str, Any] = json.loads(line)
    return record


def test_allowed_fields_are_logged(out: io.StringIO) -> None:
    logging.getLogger("casedesk.http").info(
        "request", extra={"request_id": "01J", "route": "/documents/{id}", "status": 200}
    )
    line = only_line(out)
    assert line.pop("time").endswith("Z")
    assert line == {
        "level": "info",
        "logger": "casedesk.http",
        "event": "request",
        "request_id": "01J",
        "route": "/documents/{id}",
        "status": 200,
    }


@pytest.mark.parametrize(
    "field", ["question", "answer", "text", "file_name", "ip", "authorization"]
)
def test_unlisted_field_dropped(out: io.StringIO, field: str) -> None:
    logging.getLogger("casedesk").info("request", extra={field: SECRET, "status": 200})
    assert only_line(out)["status"] == 200
    assert SECRET not in out.getvalue()
    assert field not in out.getvalue()


def test_allowed_field_with_nested_value_dropped(out: io.StringIO) -> None:
    logging.getLogger("casedesk").info("request", extra={"user_id": {"question": SECRET}})
    assert "user_id" not in only_line(out)


@pytest.mark.parametrize(
    ("message", "args"),
    [(f"asked {SECRET}", ()), ("asked %s", (SECRET,)), (SECRET, ()), ("%s", (SECRET,))],
)
def test_free_text_message_dropped(
    out: io.StringIO, message: str, args: tuple[object, ...]
) -> None:
    logging.getLogger("some.library").warning(message, *args)
    line = only_line(out)
    assert line["event"] == "unnamed"
    assert line["logger"] == "some.library"
    assert line["at"].startswith("test_p0_log.py:")
    assert "pilot" not in out.getvalue()


def test_one_word_message_from_a_library_dropped(out: io.StringIO) -> None:
    logging.getLogger("some.library").warning("secrettoken")
    assert "secrettoken" not in out.getvalue()


def test_exception_text_absent(out: io.StringIO) -> None:
    try:
        try:
            raise KeyError(SECRET)
        except KeyError as cause:
            raise ValueError(SECRET) from cause
    except ValueError:
        logging.getLogger("casedesk").exception("request_failed")
    line = only_line(out)
    assert line["event"] == "request_failed"
    assert line["error"] == "ValueError"
    assert line["error_at"].startswith("test_p0_log.py:")
    assert "pilot" not in out.getvalue()


def test_level_applies(out: io.StringIO) -> None:
    logging.getLogger("casedesk").debug("request")
    assert out.getvalue() == ""


def test_setting_up_twice_logs_once(out: io.StringIO) -> None:
    setup_logging("info", out)
    logging.getLogger("casedesk").info("request")
    only_line(out)
