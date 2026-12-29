from collections.abc import Mapping
from pathlib import Path

import pytest

from casedesk.core.metrics import Place
from casedesk.evals.compare import Vectors, measure, report, save
from casedesk.evals.gold import NotMeasurable, Question, Span, add_question

DOC = "ab" * 32
PLACES = [Place(DOC, at, at + 10) for at in range(0, 40, 10)]


def vectors(lists: Mapping[str, Mapping[str, list[int]]]) -> Vectors:
    # By meaning, the order is always 0, 1, 2, 3.
    passages = [[1.0, 0.0], [1.0, 0.1], [1.0, 0.2], [1.0, 0.3]]
    asked = {"First?": [1.0, 0.0], "Last?": [1.0, 0.0], "Final?": [1.0, 0.0]}
    return Vectors("model", PLACES, passages, asked, lists)


def question(id: str, text: str, *places: int, group: str = "tune") -> Question:
    """One part for each place."""
    parts = [
        [Span(document_sha=DOC, start=10 * place, end=10 * place + 4, text="text")]
        for place in places
    ]
    return Question.model_validate(
        {"id": id, "set": group, "drafted": "hand", "question": text, "parts": parts}
    )


QUESTIONS = [
    question("q001", "First?", 0),
    question("q002", "Last?", 3, 1),
    question("q003", "Final?", 2, group="final"),
]
LISTS = {
    "built-in": {"First?": [], "Last?": [1], "Final?": [2]},
    "words": {"First?": [2, 0], "Last?": [3, 2], "Final?": [2]},
}


def test_ranks_of_every_search() -> None:
    saved = vectors(LISTS)
    ranks = {
        search: [result.ranks for result in measure(QUESTIONS, saved, "tune", search)]
        for search in ("built-in", "words", "meaning", "both")
    }
    assert ranks["built-in"] == [[None], [None, 1]]
    assert ranks["words"] == [[2], [1, None]]
    assert ranks["meaning"] == [[1], [4, 2]]
    # First?  0: 1/61 + 1/62 = 0.0325    2: 1/63 + 1/61 = 0.0323    1: 1/62    3: 1/64
    # Last?   3: 1/64 + 1/61 = 0.0320    2: 1/63 + 1/62 = 0.0320 (a little less)
    #         0: 1/61 = 0.0164           1: 1/62 = 0.0161
    assert ranks["both"] == [[1], [1, 4]]


def test_a_missing_list_is_not_scored_as_nothing_found() -> None:
    with pytest.raises(NotMeasurable, match="q001 .* casedesk vectors"):
        measure(QUESTIONS, vectors({"words": {}}), "tune", "words")


def test_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gold, file, folder = tmp_path / "gold.jsonl", tmp_path / "v.npz", tmp_path / "new" / "results"
    for each in QUESTIONS:
        add_question(gold, each)
    save(file, vectors(LISTS))
    report(gold, file, "tune", folder)
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    # Recall: built-in 0 and 1/2, words 1 and 1/2, the others all found.
    found = {line.split()[0]: line.split()[1] for line in lines[-5:-1]}
    assert found["built-in"] == "0.250"
    assert found["words"] == "0.750"
    assert found["meaning"] == found["both"] == "1.000"
    # nDCG. meaning: 1 and (0.63093 + 0.43068) / 1.63093 = 0.65092, so 0.825 on average.
    #       both:    1 and (1 + 0.43068) / 1.63093 = 0.87721, so 0.939. That is 0.113 more.
    assert "both - meaning +0.000 (+0.000 to +0.000) +0.113 (+0.000 to +0.226)" in lines
    # One line per question, so that two runs can be compared.
    assert (folder / "tune.csv").read_text() == (
        "id,built-in,words,meaning,both,question\nq001,-,2,1,1,First?\nq002,- 1,1 -,4 2,1 4,Last?\n"
    )
    assert not (folder / "final.csv").exists()
