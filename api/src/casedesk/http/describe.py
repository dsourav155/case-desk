"""What the API description says about errors: which ones a route can give, with examples."""

from typing import Any

from fastapi.routing import APIRoute

from casedesk.core.envelope import Failure, failure
from casedesk.core.errors import MESSAGES, STATUS, AppError, Code

SIGNED_IN: tuple[Code, ...] = ("UNAUTHENTICATED", "RATE_LIMITED", "UNAVAILABLE")
IN_WORKSPACE: tuple[Code, ...] = (*SIGNED_IN, "NOT_FOUND", "VALIDATION_ERROR")

_MAY_SAY_WHEN = {429, 503}


def errors(*codes: Code, before_events: bool = False) -> dict[int | str, dict[str, Any]]:
    """For a route's `responses`. A crash is possible anywhere, so it is always added.

    before_events: the route sends events, but its errors are still JSON. FastAPI would describe
    a "model" as events too, so there the shape is named directly.
    """
    by_status: dict[int, list[Code]] = {}
    for code in dict.fromkeys((*codes, "INTERNAL_ERROR")):
        by_status.setdefault(STATUS[code], []).append(code)
    described: dict[int | str, dict[str, Any]] = {}
    for status, same in sorted(by_status.items()):
        described[status] = {
            "model": Failure,
            "description": " or ".join(f"`{code}`" for code in same),
            "content": {
                "application/json": {
                    "examples": {
                        code: {
                            "summary": MESSAGES[code],
                            "value": failure(
                                AppError(code), "01JZ0000000000000000000000"
                            ).model_dump(),
                        }
                        for code in same
                    }
                }
            },
        }
        if before_events:
            del described[status]["model"]
            json_reply = described[status]["content"]["application/json"]
            json_reply["schema"] = {"$ref": "#/components/schemas/Failure"}
        if status in _MAY_SAY_WHEN:
            described[status]["headers"] = {
                "Retry-After": {
                    "description": "Seconds to wait before trying again, if known.",
                    "schema": {"type": "integer"},
                }
            }
    return described


def operation_id(route: APIRoute) -> str:
    """Short and stable, because generated clients use it as a name."""
    return "_".join([*map(str, route.tags), route.name])
