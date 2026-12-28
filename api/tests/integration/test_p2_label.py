import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import psycopg

TEXT = "The first line\nThe left engine\nlost oil pressure"


def test_the_command(
    address: Callable[[str], str], connect: Callable[[str], psycopg.Connection], tmp_path: Path
) -> None:
    db = connect("api")
    sha = "ab" * 32
    db.execute("INSERT INTO app.workspaces (id, name) VALUES ('l', 'L')")
    try:
        for id, status, file in (("d", "ready", sha), ("later", "processing", "cd" * 32)):
            db.execute(
                "INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count,"
                " char_count, status, uploaded_by)"
                " VALUES (%s, 'l', %s, %s, 'text/plain', 1, %s, %s, 'u')",
                (id, f"Name {id}", bytes.fromhex(file), len(TEXT), status),
            )
        db.execute(
            "INSERT INTO app.pages (document_id, number, start_offset, text)"
            " VALUES ('d', 1, 0, %s)",
            (TEXT,),
        )

        def run(workspace: str, typed: str, *command: str) -> subprocess.CompletedProcess[str]:
            file = str(tmp_path / "gold.jsonl")
            return subprocess.run(  # noqa: S603
                [sys.executable, "-m", "casedesk.cli", *(command or ("label", "--set", "tune"))]
                + ["--workspace", workspace, "--file", file],
                # The laptop's model would refuse to connect here: labelling must never need it.
                env={"DATABASE_URL": address("api"), "CASE_EMBED_PROVIDER": "ollama"},
                input=typed,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )

        done = run("l", "What failed?\n1\n1\n2-3\ny\n\n\n")
        assert done.returncode == 0, done.stderr
        assert "Name d" in done.stdout
        assert "Name later" not in done.stdout
        [[span]] = json.loads((tmp_path / "gold.jsonl").read_text())["parts"]
        assert span == {
            "document_sha": sha,
            "start": 15,
            "end": 48,
            "text": "The left engine\nlost oil pressure",
        }
        drafts = tmp_path / "drafts.jsonl"
        text = (tmp_path / "gold.jsonl").read_text()
        drafts.write_text(text.replace("What failed?", "What broke?"))
        done = run("l", "\ny\n\n", "review", "--drafts", str(drafts))
        assert done.returncode == 0, done.stderr
        assert "[[The left engine\nlost oil pressure]]" in done.stdout
        assert drafts.read_text() == ""
        assert "What broke?" in (tmp_path / "gold.jsonl").read_text()
        missing = run("nowhere", "")
        assert missing.returncode == 1
        assert "no documents" in missing.stderr
    finally:
        db.execute("DELETE FROM app.workspaces WHERE id = 'l'")


def test_labelling_cannot_be_steered_by_search() -> None:
    """The answer key must not favour what search already finds."""
    code = (
        "import sys, casedesk.evals.label\n"
        "print([m for m in sys.modules if m.startswith(('openai', 'casedesk.llm'))])"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"
    source = Path(__file__).parents[2] / "src/casedesk/evals/label.py"
    assert "search" not in source.read_text()
