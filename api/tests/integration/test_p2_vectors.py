import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path

import pytest

from casedesk.cli import Pool, Problem, save_vectors
from casedesk.core.metrics import Place
from casedesk.db.pool import open_pool
from casedesk.db.repo import NewDocument, NewPassage, Page, for_workspace
from casedesk.evals.compare import load
from casedesk.evals.gold import Question, Span, add_question
from casedesk.llm.fake import FakeEmbedder

TEXTS = ["The left engine", "lost oil pressure", "over the lake"]


@pytest.fixture
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as connection:
            await connection.execute("INSERT INTO app.workspaces (id, name) VALUES ('v', 'V')")
        yield pool
        async with pool.connection() as connection:
            await connection.execute("DELETE FROM app.workspaces WHERE id = 'v'")


@pytest.fixture
def gold(tmp_path: Path) -> Path:
    file = tmp_path / "gold.jsonl"
    span = Span(document_sha="02" * 32, start=0, end=4, text="text")
    for number in range(40):  # more than fit in one request
        text = f"Question {number}?" if number else "Which engine lost oil?"
        id = f"q{number:03}"
        question = Question(id=id, set="tune", drafted="hand", question=text, parts=[[span]])
        add_question(file, question)
    add_question(
        file, Question(id="q040", set="unanswerable", drafted="hand", question="No?", parts=[])
    )
    return file


async def add(
    pool: Pool, number: int, *, embedded: bool = True, texts: Sequence[str] = TEXTS
) -> None:
    async with pool.connection() as connection:
        repo = for_workspace(connection, "v")
        name = f"v{number}"
        document = NewDocument(name, name, None, bytes([number]) * 32, "text/plain", 9, "u")
        assert await repo.add_document(document, [Page(1, 0, "Some text")])
        vectors, _ = await FakeEmbedder().embed(texts)
        passages = [
            NewPassage(f"{name}{i}", i, 1, i * 10, i * 10 + 5, text, vector if embedded else None)
            for i, (text, vector) in enumerate(zip(texts, vectors, strict=True))
        ]
        assert await repo.save_passages(name, 0, passages)


async def test_saves_every_passage_and_every_question_with_an_answer(
    pool: Pool, gold: Path, tmp_path: Path
) -> None:
    await add(pool, 2)
    await add(pool, 1)
    await add(pool, 3)
    async with pool.connection() as connection:
        await connection.execute("UPDATE app.documents SET status = 'processing' WHERE id = 'v3'")
    await save_vectors(pool, FakeEmbedder(), "the-model", "v", gold, tmp_path / "v.npz")
    saved = load(tmp_path / "v.npz")
    assert saved.model == "the-model"
    assert saved.places == [
        Place(sha * 32, start, start + 5) for sha in ("01", "02") for start in (0, 10, 20)
    ]
    vectors, _ = await FakeEmbedder().embed(TEXTS)
    for number, vector in enumerate(vectors * 2):
        assert saved.passages[number] == pytest.approx(vector, abs=1e-6)
    texts = ["Which engine lost oil?"] + [f"Question {number}?" for number in range(1, 40)]
    assert list(saved.questions) == texts
    expected, _ = await FakeEmbedder().embed(texts)
    for text, vector in zip(texts, expected, strict=True):
        assert saved.questions[text] == pytest.approx(vector, abs=1e-6)


async def test_saves_what_both_word_searches_find(pool: Pool, gold: Path, tmp_path: Path) -> None:
    await add(pool, 2, texts=["oil oil oil"])
    await add(pool, 1)
    await save_vectors(pool, FakeEmbedder(), "the-model", "v", gold, tmp_path / "v.npz")
    saved = load(tmp_path / "v.npz")
    # 0 "The left engine", 1 "lost oil pressure", 3 "oil oil oil"
    # The built-in ranking adds up every repeat. Ours prefers rare words, such as "engine".
    assert saved.lists["built-in"]["Which engine lost oil?"] == [3, 1, 0]
    assert saved.lists["words"]["Which engine lost oil?"] == [1, 0, 3]
    assert saved.lists["words"]["Question 7?"] == saved.lists["built-in"]["Question 7?"] == []


async def test_refuses_a_workspace_that_is_empty_or_has_no_vectors(
    pool: Pool, gold: Path, tmp_path: Path
) -> None:
    async def refused() -> None:
        with pytest.raises(Problem, match="no documents, or passages without a vector"):
            await save_vectors(pool, FakeEmbedder(), "m", "v", gold, tmp_path / "v.npz")

    await refused()
    await add(pool, 1, embedded=False)
    await refused()
    assert not (tmp_path / "v.npz").exists()


async def test_refuses_when_there_is_nothing_to_ask(pool: Pool, tmp_path: Path) -> None:
    await add(pool, 1)
    with pytest.raises(Problem, match="no questions"):
        await save_vectors(pool, FakeEmbedder(), "m", "v", tmp_path / "none", tmp_path / "v.npz")


def test_made_up_vectors_are_refused(address: Callable[[str], str], tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "casedesk.cli", "vectors", "--workspace", "v"],
        env={"DATABASE_URL": address("api")},  # the fake embedder is the default
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert done.returncode == 1
    assert "CASE_EMBED_PROVIDER" in done.stderr
