import asyncio
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from casedesk.cli import Manifest, read_questions
from casedesk.core.ids import new_id
from casedesk.db.jobs import claim

FIXTURES = Path(__file__).parents[1] / "fixtures"
SAMPLES = Path(__file__).parents[3] / "samples"

type Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def run(address: Callable[[str], str]) -> Run:
    def _run(*args: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [sys.executable, "-m", "casedesk.cli", *map(str, args)],
            env={"DATABASE_URL": address("api")},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    return _run


@pytest.fixture
def db(connect: Callable[[str], psycopg.Connection]) -> Iterator[psycopg.Connection]:
    connection = connect("api")
    yield connection
    connection.execute("DELETE FROM app.workspaces")


@pytest.fixture
def workspace(run: Run, db: psycopg.Connection) -> str:
    return run("workspace", "create", "Case one").stdout.strip()


def make_folder(folder: Path, *files: str, **changes: object) -> Path:
    documents = []
    for file in files:
        data = (FIXTURES / file).read_bytes()
        (folder / file).write_bytes(data)
        documents.append(
            {
                "file": file,
                "name": f"Name of {file}",
                "source_url": f"https://example.com/{file}",
                "sha256": hashlib.sha256(data).hexdigest(),
                **changes,
            }
        )
    manifest = {"credit": "Example", "documents": documents}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


def documents(db: psycopg.Connection) -> list[Any]:
    return db.execute(
        "SELECT name, status, source_url, (SELECT count(*) > 0 FROM app.passages"
        " WHERE document_id = d.id) FROM app.documents d ORDER BY name"
    ).fetchall()


def test_create_a_workspace(run: Run, db: psycopg.Connection) -> None:
    done = run("workspace", "create", "Case one", "--owner", "user-1")
    assert (done.returncode, done.stderr) == (0, "")
    id = done.stdout.strip()
    assert db.execute(
        "SELECT id, name, is_sample, daily_neurons FROM app.workspaces"
    ).fetchall() == [(id, "Case one", False, 2000)]
    assert db.execute("SELECT workspace_id, user_id, role FROM app.memberships").fetchall() == [
        (id, "user-1", "owner")
    ]


def test_create_the_sample_workspace(run: Run, db: psycopg.Connection) -> None:
    assert run("workspace", "create", "Sample", "--sample").returncode == 0
    assert db.execute("SELECT is_sample, daily_neurons FROM app.workspaces").fetchall() == [
        (True, 5000)
    ]
    assert db.execute("SELECT 1 FROM app.memberships").fetchall() == []


def test_live_items_are_switched_on_and_off(run: Run, db: psycopg.Connection) -> None:
    id = run("workspace", "create", "Case one").stdout.strip()
    other = run("workspace", "create", "Case two").stdout.strip()
    rows = "SELECT id, hub_enabled FROM app.workspaces ORDER BY name"
    assert db.execute(rows).fetchall() == [(id, False), (other, False)]
    assert run("workspace", "live", id, "on").returncode == 0
    assert db.execute(rows).fetchall() == [(id, True), (other, False)]
    assert run("workspace", "live", id, "off").returncode == 0
    assert db.execute(rows).fetchall() == [(id, False), (other, False)]
    wrong = run("workspace", "live", new_id(), "on")
    assert (wrong.returncode, wrong.stderr.strip()) == (1, "there is no such workspace")


def test_ingest_makes_every_document_ready(
    run: Run, db: psycopg.Connection, workspace: str, tmp_path: Path
) -> None:
    folder = make_folder(tmp_path, "clean.pdf", "poisoned.txt")
    done = run("ingest", folder, "--workspace", workspace)
    assert (done.returncode, done.stderr) == (0, "")
    assert documents(db) == [
        ("Name of clean.pdf", "ready", "https://example.com/clean.pdf", True),
        ("Name of poisoned.txt", "ready", "https://example.com/poisoned.txt", True),
    ]
    assert done.stdout.splitlines() == [
        "clean.pdf: ready, 2 pages",
        "poisoned.txt: ready, 1 page",
    ]

    again = run("ingest", folder, "--workspace", workspace)
    assert again.returncode == 0
    assert again.stdout.splitlines() == [
        "clean.pdf: ready, 2 pages (already there)",
        "poisoned.txt: ready, 1 page (already there)",
    ]
    assert len(documents(db)) == 2


def test_one_bad_file_does_not_stop_the_others(
    run: Run, db: psycopg.Connection, workspace: str, tmp_path: Path
) -> None:
    folder = make_folder(tmp_path, "locked.pdf", "clean.pdf")
    done = run("ingest", folder, "--workspace", workspace)
    assert done.returncode == 1
    assert "locked.pdf: refused, ENCRYPTED_FILE" in done.stderr
    assert [document[:2] for document in documents(db)] == [("Name of clean.pdf", "ready")]


@pytest.mark.parametrize("problem", ["missing", "changed"])
def test_nothing_is_loaded_unless_every_file_is_the_listed_one(
    run: Run, db: psycopg.Connection, workspace: str, tmp_path: Path, problem: str
) -> None:
    folder = make_folder(tmp_path, "clean.pdf", "poisoned.txt")
    if problem == "missing":
        (folder / "poisoned.txt").unlink()
    else:
        (folder / "poisoned.txt").write_text("another version")
    done = run("ingest", folder, "--workspace", workspace)
    assert done.returncode == 1
    assert "poisoned.txt" in done.stderr
    assert "https://example.com/poisoned.txt" in done.stderr  # where to get it
    assert documents(db) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"file": "../clean.pdf"},
        {"source_url": "http://example.com/a.pdf"},
        {"sha256": "abc"},
        {"extra": 1},
    ],
)
def test_bad_manifest_is_refused(
    run: Run, db: psycopg.Connection, workspace: str, tmp_path: Path, changes: dict[str, object]
) -> None:
    done = run("ingest", make_folder(tmp_path, "clean.pdf", **changes), "--workspace", workspace)
    assert done.returncode == 1
    assert "manifest.json" in done.stderr
    assert "Traceback" not in done.stderr
    assert documents(db) == []


def test_mistakes_are_explained(run: Run, db: psycopg.Connection, tmp_path: Path) -> None:
    for args, message in [
        (("ingest", tmp_path / "empty", "--workspace", "w"), "manifest.json"),
        (
            ("ingest", make_folder(tmp_path, "clean.pdf"), "--workspace", "nope"),
            "no workspace nope",
        ),
    ]:
        done = run(*args)
        assert done.returncode == 1
        assert message in done.stderr
        assert "Traceback" not in done.stderr


async def test_ingest_waits_for_a_document_another_worker_has(
    run: Run,
    db: psycopg.Connection,
    workspace: str,
    tmp_path: Path,
    address: Callable[[str], str],
) -> None:
    """The live app's own worker may take the document first."""
    folder = make_folder(tmp_path, "clean.pdf")
    assert run("ingest", folder, "--workspace", workspace).returncode == 0
    db.execute("UPDATE app.documents SET status = 'processing', attempts = 0")
    async with await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as other:
        assert await claim(other)
    ingest = asyncio.create_task(asyncio.to_thread(run, "ingest", folder, "--workspace", workspace))
    await asyncio.sleep(1)
    assert not ingest.done()
    db.execute("UPDATE app.documents SET status = 'ready', lease_until = NULL")
    assert (await ingest).stdout == "clean.pdf: ready, 2 pages (already there)\n"


def test_the_sample_list_is_valid_and_credits_its_publisher() -> None:
    manifest = Manifest.model_validate_json((SAMPLES / "manifest.json").read_text())
    assert len(manifest.documents) == 3
    assert "National Transportation Safety Board" in manifest.credit
    for document in manifest.documents:
        assert document.source_url.startswith("https://www.ntsb.gov/")
        assert document.name.startswith("NTSB ")


SAID = "The runway was wet and the captain was tired."


def questions(folder: Path, *asked: str) -> Path:
    file = folder / "questions.json"
    file.write_text(json.dumps(asked))
    return file


@pytest.fixture
def talking(run: Run, workspace: str, tmp_path: Path) -> str:
    """A workspace with a document that tells the fake model what to say about the runway."""
    line = json.dumps({"c": [{"id": "S1", "q": "The runway was wet and"}], "s": "It was wet."})
    text = f"{SAID}\nSAY {line}\n".encode()
    (tmp_path / "talk.txt").write_bytes(text)
    listed = {
        "file": "talk.txt",
        "name": "Talk",
        "source_url": "https://example.com/talk.txt",
        "sha256": hashlib.sha256(text).hexdigest(),
    }
    manifest = {"credit": "Example", "documents": [listed]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert run("ingest", tmp_path, "--workspace", workspace).returncode == 0
    return workspace


def samples(db: psycopg.Connection) -> list[Any]:
    return db.execute(
        "SELECT id, question FROM app.answers WHERE is_sample AND expires_at = 'infinity'"
        " AND cache_key IS NOT NULL ORDER BY id"
    ).fetchall()


def test_seed_samples_answers_the_listed_questions(
    run: Run, db: psycopg.Connection, talking: str, tmp_path: Path
) -> None:
    file = questions(tmp_path, "Was the runway wet?", "Was the captain  tired?")
    done = run("seed-samples", "--workspace", talking, "--file", file)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.count("It was wet.") == 2
    assert '"The runway was wet and"' in done.stdout  # so that a person can check it
    first = samples(db)
    assert [question for _, question in first] == ["Was the runway wet?", "Was the captain tired?"]

    # Again, with one question fewer: the old ones are replaced, not added to.
    again = run(
        "seed-samples", "--workspace", talking, "--file", questions(tmp_path, "Was the runway wet?")
    )
    assert again.returncode == 0
    assert "reused" in again.stdout
    [(id, question)] = samples(db)
    assert question == "Was the runway wet?"
    assert id not in {old for old, _ in first}


def test_seed_samples_keeps_only_full_answers(
    run: Run, db: psycopg.Connection, workspace: str, tmp_path: Path
) -> None:
    done = run("seed-samples", "--workspace", workspace, "--file", questions(tmp_path, "Why?"))
    assert done.returncode == 1
    assert "Why?: not_found" in done.stderr
    assert db.execute("SELECT 1 FROM app.answers").fetchall() == []


def test_seed_samples_saves_that_there_is_no_answer(
    run: Run, db: psycopg.Connection, talking: str, tmp_path: Path
) -> None:
    file = questions(tmp_path, "Was the runway wet?")
    odd = tmp_path / "no-answer.json"
    seed = ("seed-samples", "--workspace", talking, "--file", file, "--no-answer", odd)

    # It has an answer after all, so it is on the wrong list and isn't kept.
    odd.write_text('["Was the captain tired?"]')
    wrong = run(*seed)
    assert wrong.returncode == 1
    assert "Was the captain tired?: answered" in wrong.stderr
    assert [question for _, question in samples(db)] == ["Was the runway wet?"]

    db.execute("DELETE FROM app.passages")
    db.execute("UPDATE app.workspaces SET content_version = content_version + 1")
    file.write_text('["Why?"]')
    odd.write_text('["Which food?"]')
    for word in ("no answer, as it should be", "reused"):
        done = run(*seed)
        assert "Why?: not_found" in done.stderr
        assert "Which food?:" not in done.stderr
        assert word in done.stdout
        assert [question for _, question in samples(db)] == ["Which food?"]


@pytest.mark.parametrize("content", ["{", "[]", '[""]', "[1]"])
def test_seed_samples_explains_a_bad_list(
    run: Run, workspace: str, tmp_path: Path, content: str
) -> None:
    file = tmp_path / "questions.json"
    file.write_text(content)
    done = run("seed-samples", "--workspace", workspace, "--file", file)
    assert done.returncode == 1
    assert "questions.json" in done.stderr
    assert "Traceback" not in done.stderr
    file.write_text('["Why?"]')
    missing = run("seed-samples", "--workspace", "nope", "--file", file)
    assert "no workspace nope" in missing.stderr


def test_the_suggested_questions_are_valid() -> None:
    assert 3 <= len(read_questions(SAMPLES / "questions.json")) <= 6
    assert len(read_questions(SAMPLES / "no-answer.json")) == 1
