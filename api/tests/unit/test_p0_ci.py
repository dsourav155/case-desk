"""The checks on GitHub can read the code and nothing else."""

import re
from pathlib import Path

import pytest

WORKFLOWS = sorted((Path(__file__).parents[3] / ".github/workflows").glob("*.y*ml"))


def test_there_is_a_workflow() -> None:
    assert WORKFLOWS


@pytest.mark.parametrize("file", WORKFLOWS, ids=lambda file: file.name)
def test_workflow_is_pinned_and_read_only(file: Path) -> None:
    text = file.read_text()
    # A tag can be moved to other code later; a full commit hash can't.
    for action in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action
    # Set once, for the whole file, so no job can ask for more.
    assert text.count("permissions:") == 1
    assert "\npermissions:\n  contents: read\n\n" in text
    assert "secrets." not in text
    assert "pull_request_target" not in text
    assert text.count("actions/checkout@") == text.count("persist-credentials: false")
