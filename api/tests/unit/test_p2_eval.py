import subprocess
import sys
from pathlib import Path

import pytest

from casedesk.core.metrics import Place
from casedesk.evals.compare import Vectors, load, measure, nearest, save
from casedesk.evals.gold import NotMeasurable, Question, Span

DOC = "ab" * 32
OTHER = "cd" * 32
PLACES = [Place(DOC, 0, 10), Place(DOC, 10, 20), Place(OTHER, 0, 10)]


def vectors(*questions: tuple[str, list[float]], places: list[Place] = PLACES) -> Vectors:
    # Seen from [1, 0]: the second passage is nearest, then the third, then the first.
    passages = [[0.0, 2.0], [3.0, 0.0], [5.0, 5.0]]  # the third is the longest
    # The lists found by words are made up. They hold places by number.
    lists = {
        "built-in": {text: [0] for text, _ in questions},
        "words": {text: [0, 1] for text, _ in questions},
    }
    return Vectors("model", places, passages, dict(questions), lists)


def question(id: str, text: str, *places: tuple[str, int], group: str = "tune") -> Question:
    """One part for each place."""
    parts = [[Span(document_sha=sha, start=at, end=at + 4, text="text")] for sha, at in places]
    return Question.model_validate(
        {"id": id, "set": group, "drafted": "hand", "question": text, "parts": parts}
    )


def test_nearest_first_by_direction_not_length() -> None:
    assert nearest(vectors(("Q?", [1, 0])), "Q?", 3) == [PLACES[1], PLACES[2], PLACES[0]]
    assert nearest(vectors(("Q?", [1, 0])), "Q?", 1) == [PLACES[1]]


def test_equally_near_passages_keep_their_order() -> None:
    same = Vectors("model", PLACES, [[1.0, 0.0]] * 3, {"Q?": [1.0, 0.0]}, {})
    assert nearest(same, "Q?", 3) == PLACES


def test_saved_and_loaded_vectors_give_the_same(tmp_path: Path) -> None:
    before = vectors(("Où?", [0.123456789, 1]), ("Q?", [1, 0]))
    save(tmp_path / "new" / "v.npz", before)
    after = load(tmp_path / "new" / "v.npz")
    assert (after.model, after.places) == ("model", PLACES)
    assert list(after.questions) == ["Où?", "Q?"]
    assert after.questions["Où?"] == pytest.approx([0.123456789, 1])
    assert nearest(after, "Où?", 3) == nearest(before, "Où?", 3)
    assert after.lists == before.lists


def test_measure() -> None:
    questions = [
        question("q001", "First?", (DOC, 12)),  # rank 1
        question("q002", "Both?", (DOC, 12), (DOC, 2)),  # ranks 1 and 3
        question("q003", "Final?", (DOC, 2), group="final"),
        question("q004", "None?", group="unanswerable"),
    ]
    saved = vectors(("First?", [1, 0]), ("Both?", [1, 0]), ("Final?", [1, 0]))
    first, both = measure(questions, saved, "tune")
    assert (first.question.id, first.ranks, first.recall, first.ndcg) == ("q001", [1], 1, 1)
    assert (both.question.id, both.ranks, both.recall) == ("q002", [1, 3], 1)
    assert both.ndcg == pytest.approx(0.91972, abs=0.00001)  # (1 + 0.5) / 1.63093
    [final] = measure(questions, saved, "final")
    assert final.ranks == [3]


def test_only_the_first_5_count_for_recall_and_the_first_10_for_ndcg() -> None:
    places = [Place(DOC, at, at + 10) for at in range(0, 120, 10)]
    passages = [[1.0, at / 10] for at in range(12)]  # nearest first
    asked = {"Fifth?": [1.0, 0.0], "Sixth?": [1.0, 0.0], "Eleventh?": [1.0, 0.0]}
    questions = [
        question("q001", "Fifth?", (DOC, 42)),
        question("q002", "Sixth?", (DOC, 52)),
        question("q003", "Eleventh?", (DOC, 102)),
    ]
    results = measure(questions, Vectors("model", places, passages, asked, {}), "tune")
    assert [r.recall for r in results] == [1, 0, 0]
    assert [round(r.ndcg, 3) for r in results] == [0.387, 0.356, 0]
    assert results[2].ranks == [11]  # still shown, to see how far off it was


@pytest.mark.parametrize(
    ("changed", "why"),
    [
        (question("q001", "New?", (DOC, 2)), "q001 has no saved vector"),
        # Would otherwise look like search not finding it.
        (question("q001", "Q?", ("ef" * 32, 2)), "q001 .* document"),
        (question("q001", "Q?", (DOC, 2), group="final"), "no tune questions"),
    ],
)
def test_what_cannot_be_measured_is_not_scored(changed: Question, why: str) -> None:
    with pytest.raises(NotMeasurable, match=why):
        measure([changed], vectors(("Q?", [1, 0])), "tune")


@pytest.mark.parametrize("content", [None, b"", b"not vectors", b"PK\x03\x04cut short"])
def test_missing_or_broken_file(tmp_path: Path, content: bytes | None) -> None:
    file = tmp_path / "v.npz"
    if content is not None:
        file.write_bytes(content)
    with pytest.raises(NotMeasurable, match="casedesk vectors"):
        load(file)


def test_command_needs_no_settings_database_or_account(tmp_path: Path) -> None:
    gold, file = tmp_path / "gold.jsonl", tmp_path / "v.npz"
    lines = [
        question("q001", "First?", (DOC, 12)),  # rank 1
        question("q002", "Last?", (DOC, 2)),  # rank 3
        question("q003", "Final?", (DOC, 2), group="final"),
    ]
    gold.write_text("".join(q.model_dump_json() + "\n" for q in lines))
    save(file, vectors(("First?", [1, 0]), ("Last?", [1, 0]), ("Final?", [1, 0])))

    def run(*more: str) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, "-m", "casedesk.cli", "eval", "--file", str(gold)]
        return subprocess.run(  # noqa: S603
            [*command, "--vectors", str(file), "--results", str(tmp_path / "results"), *more],
            env={},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    done = run()
    assert done.returncode == 0, done.stderr
    assert "q001" in done.stdout
    assert "q003" not in done.stdout  # the final questions only when asked for
    lines_out = [" ".join(line.split()) for line in done.stdout.splitlines()]
    assert any(line.startswith("meaning 1.000 (1.000 to 1.000) 0.750 (") for line in lines_out)
    assert "q003" in run("--set", "final").stdout
    file.unlink()
    failed = run()
    assert failed.returncode == 1
    assert "casedesk vectors" in failed.stderr
    assert "Traceback" not in failed.stderr


def test_other_commands_do_not_need_numpy() -> None:
    code = "import sys, casedesk.cli; sys.exit('numpy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
