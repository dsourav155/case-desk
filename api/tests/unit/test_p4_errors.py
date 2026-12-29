from typing import get_args

import pytest

from casedesk.core.envelope import failure, success
from casedesk.core.errors import MESSAGES, STATUS, AppError, Code
from casedesk.intake.extract import Code as FileCode


def test_every_code_has_its_status() -> None:
    assert STATUS == {
        "VALIDATION_ERROR": 422,
        "UNAUTHENTICATED": 401,
        "FORBIDDEN": 403,
        "NOT_FOUND": 404,
        "CONFLICT": 409,
        "PAYLOAD_TOO_LARGE": 413,
        "UNSUPPORTED_FILE": 415,
        "ENCRYPTED_FILE": 422,
        "DAMAGED_FILE": 422,
        "NO_TEXT": 422,
        "TOO_MANY_PAGES": 422,
        "RATE_LIMITED": 429,
        "BUDGET_EXCEEDED": 429,
        "MODEL_ERROR": 502,
        "MODEL_BUSY": 503,
        "UNAVAILABLE": 503,
        "INTERNAL_ERROR": 500,
    }
    codes = set(get_args(Code.__value__))
    assert codes == set(STATUS) == set(MESSAGES)
    assert set(get_args(FileCode.__value__)) < codes


def test_envelopes_have_one_shape() -> None:
    assert success({"a": 1}, "r1").model_dump() == {
        "ok": True,
        "data": {"a": 1},
        "error": None,
        "request_id": "r1",
    }
    assert failure(AppError("NOT_FOUND"), "r2").model_dump() == {
        "ok": False,
        "data": None,
        "error": {"code": "NOT_FOUND", "message": MESSAGES["NOT_FOUND"], "details": None},
        "request_id": "r2",
    }


@pytest.mark.parametrize("message", MESSAGES.values())
def test_messages_are_for_people(message: str) -> None:
    assert message[0].isupper()
    assert message.endswith(".")
