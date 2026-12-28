"""Commits made-up secrets to a throwaway repository that uses the real hook and rules."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
# Looks random to the scanner, but is the same every run. Built here so that this file has no key.
FAKE = hashlib.sha256(b"not a real secret").hexdigest()[:40]


def git(repo: Path, *args: str, path: str = os.environ["PATH"]) -> tuple[bool, str]:
    run = subprocess.run(  # noqa: S603
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
        check=False,
        cwd=repo,
        env={"PATH": path, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return run.returncode == 0, run.stdout + run.stderr


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / ".githooks", tmp_path / ".githooks")
    shutil.copy(ROOT / ".gitleaks.toml", tmp_path)
    git(tmp_path, "init")
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    return tmp_path


def commit(repo: Path, text: str, file: str = "notes.txt", **kwargs: str) -> tuple[bool, str]:
    (repo / file).write_text(text + "\n")
    git(repo, "add", file)
    return git(repo, "commit", "-m", "test", **kwargs)


@pytest.mark.parametrize("file", ["settings.py", ".env.example"])
@pytest.mark.parametrize(
    "text",
    [
        f"CASE_LLM_API_KEY={FAKE}",
        f"DATABASE_URL=postgresql://owner:{FAKE}@ep-a-1.eu-central-1.aws.neon.tech/casedesk",
        f"url = 'postgres://owner:{FAKE}@10.0.0.5:5432/casedesk'",
        # A local name in front must not make a remote server look local.
        f"postgresql+psycopg://owner:{FAKE}@localhost.evil.net/casedesk",
    ],
)
def test_a_planted_secret_blocks_the_commit(repo: Path, file: str, text: str) -> None:
    committed, output = commit(repo, text, file)
    assert not committed
    assert "leaks found: 1" in output
    assert FAKE not in output


@pytest.mark.parametrize(
    "text",
    [
        "Nothing secret here.",
        "CASE_LLM_API_KEY=",
        "postgresql://api:api@127.0.0.1:5433/casedesk",
        "postgresql://api:api@localhost/casedesk",
        "postgresql://api:<password>@ep-a-1.aws.neon.tech/casedesk",
        "postgresql://ep-a-1.aws.neon.tech/casedesk",
    ],
)
def test_ordinary_text_can_be_committed(repo: Path, text: str) -> None:
    committed, output = commit(repo, text)
    assert committed, output


def test_no_scanner_means_no_commit(repo: Path) -> None:
    committed, output = commit(repo, "Nothing secret here.", path="/usr/bin:/bin")
    assert not committed
    assert "gitleaks is not installed" in output
