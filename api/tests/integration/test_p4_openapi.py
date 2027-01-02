import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts

from casedesk import __version__
from casedesk.config import load_settings
from casedesk.core.errors import STATUS
from casedesk.http.access import ALLOWED, Allow
from casedesk.http.app import create_app, description

SAVED = Path(__file__).parents[2] / "openapi.json"
API = json.loads(description())
OPERATIONS = [
    pytest.param(path, method, operation, id=f"{method} {path}")
    for path, methods in API["paths"].items()
    for method, operation in methods.items()
]


def codes(operation: dict[str, Any]) -> set[str]:
    return {
        code
        for reply in operation["responses"].values()
        for code in reply["content"].get("application/json", {}).get("examples", {})
    }


def test_the_saved_description_is_up_to_date() -> None:
    assert SAVED.read_text() == description(), "run `make openapi`"


def test_the_description_names_this_release() -> None:
    assert API["info"]["version"] == __version__


@pytest.mark.parametrize(("path", "method", "operation"), OPERATIONS)
def test_errors_have_their_status_shape_and_example(
    path: str, method: str, operation: dict[str, Any]
) -> None:
    for status, reply in operation["responses"].items():
        if "text/event-stream" in reply["content"]:
            assert status == "200"
            continue
        content = reply["content"]["application/json"]
        name = content["schema"]["$ref"].rpartition("/")[2]
        if status < "400":
            assert name.startswith("Envelope_")
            continue
        assert name == "Failure"
        assert content["examples"]
        for code, example in content["examples"].items():
            assert str(STATUS[code]) == status
            assert example["value"]["error"]["code"] == code
            assert code in reply["description"]
        assert ("Retry-After" in reply.get("headers", {})) == (status in {"429", "503"})
    assert "INTERNAL_ERROR" in codes(operation)


def _dependencies(dependant: Dependant) -> list[Any]:
    found = [dependant.call]
    for inner in dependant.dependencies:
        found += _dependencies(inner)
    return found


def test_errors_follow_from_what_a_route_asks_for() -> None:
    app = create_app(load_settings({"DATABASE_URL": "postgresql://not-used"}))
    seen = 0
    for route in iter_route_contexts(app.routes):
        assert route.path
        assert route.methods
        operation = API["paths"][route.path][next(iter(route.methods)).lower()]
        needed = {"INTERNAL_ERROR"}
        if route.path.startswith("/v1/"):
            needed |= {"UNAUTHENTICATED", "RATE_LIMITED", "UNAVAILABLE"}
            assert operation["security"] == [{"HTTPBearer": []}]
        if operation.get("parameters") or "requestBody" in operation:
            needed.add("VALIDATION_ERROR")
        if "requestBody" in operation:
            needed.add("PAYLOAD_TOO_LARGE")
        documented = codes(operation)
        assert needed <= documented, route.path
        actions = [d.action for d in _dependencies(route.dependant) if isinstance(d, Allow)]
        refused = any(action not in ALLOWED[role] for action in actions for role in ALLOWED)
        # Not in a workspace yet, but visitors are refused and the invite may not exist.
        joins = route.path == "/v1/invites/accept"
        # Visitors can't make a workspace either.
        makes = (route.path, route.methods) == ("/v1/workspaces", {"POST"})
        assert ("FORBIDDEN" in documented) == (refused or joins or makes), route.path
        assert ("NOT_FOUND" in documented) == (bool(actions) or joins), route.path
        seen += 1
    assert seen == len(OPERATIONS) == 25


def test_names_for_generated_clients() -> None:
    names = [
        operation["operationId"] for path in API["paths"].values() for operation in path.values()
    ]
    assert names == [
        "health_live",
        "health_awake",
        "health_ready",
        "workspaces_list_mine",
        "workspaces_create",
        "workspaces_get_one",
        "workspaces_change",
        "workspaces_live",
        "documents_upload",
        "documents_list_all",
        "documents_get_one",
        "documents_delete",
        "documents_get_page",
        "search_passages",
        "answers_ask",
        "answers_list_mine",
        "answers_get_one",
        "members_list_all",
        "members_remove",
        "invites_list_open",
        "invites_create",
        "invites_cancel",
        "invites_accept",
        "audit_list_all",
        "usage_get_totals",
    ]


def test_an_upload_is_described_as_a_file() -> None:
    upload = API["paths"]["/v1/workspaces/{workspace_id}/documents"]["post"]
    assert list(upload["requestBody"]["content"]) == ["application/octet-stream"]
    assert {"200", "202"} <= set(upload["responses"])


def test_an_answer_is_described_as_events() -> None:
    reply = API["paths"]["/v1/workspaces/{workspace_id}/answers"]["post"]["responses"]["200"]
    assert list(reply["content"]) == ["text/event-stream"]
    assert reply["content"]["text/event-stream"]["schema"]["$ref"].endswith("/AnswerEvent")
    names = {
        API["components"]["schemas"][choice["$ref"].rpartition("/")[2]]["properties"]["event"][
            "const"
        ]
        for choice in API["components"]["schemas"]["AnswerEvent"]["anyOf"]
    }
    assert names == {"status", "step", "sentence", "done", "error"}


def test_nothing_about_this_computer_or_the_framework_leaks_in() -> None:
    text = description()
    assert "HTTPValidationError" not in text
    assert "not-used" not in text
    assert "localhost" not in text
