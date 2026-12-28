"""Runs the real `make check` on a small copy of the project, with lint and types stubbed."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]

# Stands in for uv: runs pytest for real, and fails the one tool named in FAIL.
FAKE_UV = f"""#!/bin/sh
cd "$2" && shift 4
[ "$1" = "$FAIL" ] && exit 1
[ "$1" = pytest ] || exit 0
exec "{sys.executable}" -m "$@"
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "bin").mkdir()
    (tmp_path / "api/tests").mkdir(parents=True)
    (tmp_path / "api/pytest.ini").write_text("[pytest]\n")
    shutil.copy(ROOT / "Makefile", tmp_path)
    shutil.copy(ROOT / "scripts/check.sh", tmp_path / "scripts")
    uv = tmp_path / "bin/uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    add_test(tmp_path, "good", passes=True)
    list_tests(tmp_path, "# a comment\n\ntests/test_good.py\n")
    return tmp_path


def add_test(project: Path, name: str, *, passes: bool) -> None:
    file = project / f"api/tests/test_{name}.py"
    file.write_text(f"def test_{name}() -> None:\n    assert {passes}\n")


def list_tests(project: Path, text: str) -> None:
    (project / "api/tests/DONE").write_text(text)


def check(project: Path, fail: str = "") -> tuple[bool, str]:
    path = f"{project / 'bin'}:{os.environ['PATH']}"
    run = subprocess.run(
        ["make", "check"],  # noqa: S607
        check=False,
        cwd=project,
        env={"PATH": path, "FAIL": fail},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return run.returncode == 0, run.stdout + run.stderr


def test_passes_when_every_listed_test_passes(project: Path) -> None:
    passed, output = check(project)
    assert passed, output
    assert "1 passed" in output


def test_fails_on_a_broken_listed_test(project: Path) -> None:
    add_test(project, "bad", passes=False)
    # No newline at the end: the last line must still count.
    list_tests(project, "tests/test_good.py\ntests/test_bad.py")
    passed, output = check(project)
    assert not passed
    assert "1 failed, 1 passed" in output


def test_fails_when_a_listed_file_is_missing(project: Path) -> None:
    list_tests(project, "tests/test_good.py\ntests/test_gone.py\n")
    passed, output = check(project)
    assert not passed
    assert "listed in api/tests/DONE but missing: tests/test_gone.py" in output


@pytest.mark.parametrize("text", ["", "# only a comment\n"])
def test_fails_when_nothing_is_listed(project: Path, text: str) -> None:
    list_tests(project, text)
    passed, output = check(project)
    assert not passed
    assert "no tests listed in api/tests/DONE" in output


def test_fails_when_the_list_is_gone(project: Path) -> None:
    (project / "api/tests/DONE").unlink()
    passed, output = check(project)
    assert not passed
    assert "api/tests/DONE" in output


def test_names_an_unlisted_test_without_running_it(project: Path) -> None:
    add_test(project, "in_progress", passes=False)
    passed, output = check(project)
    assert passed, output
    assert "not listed yet: tests/test_in_progress.py" in output


@pytest.mark.parametrize("tool", ["ruff", "mypy"])
def test_fails_when_lint_or_types_fail(project: Path, tool: str) -> None:
    passed, _ = check(project, fail=tool)
    assert not passed
