import csv
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from casedesk.core.metrics import Place
from casedesk.db.repo import Page
from casedesk.evals.causes import Sorter, from_ranks, worst
from casedesk.evals.compare import Vectors
from casedesk.evals.gold import Question, Span
from casedesk.evals.label import Source

SHA = "ab" * 32
TEXT = "".join(f"<passage {number}>" for number in range(8))  # 11 characters each
# Pages are joined with a line break, which takes the place of one character here.
SOURCES = [Source(SHA, "The report", [Page(1, 0, TEXT[:43]), Page(2, 44, TEXT[44:])])]
PLACES = [Place(SHA, at, at + 11) for at in range(0, 88, 11)]


def question(number: int, passage: int, group: str = "tune") -> Question:
    start = passage * 11 + 1
    place = Span(document_sha=SHA, start=start, end=start + 9, text=TEXT[start : start + 9])
    return Question.model_validate(
        {
            "id": f"q{number:03}",
            "set": group,
            "drafted": "ai",
            "question": f"Question {number}?",
            "parts": [[place]],
        }
    )


# By meaning, the order is always 0 to 7. The same by words, so merging changes nothing.
QUESTIONS = [
    question(1, 0),  # first, so nothing to explain
    question(2, 1),
    question(3, 6),
    question(4, 2),
    question(5, 7, group="final"),
]


def vectors(words: Mapping[str, list[int]] | None = None) -> Vectors:
    passages = [[1.0, number / 10] for number in range(8)]
    asked = {question.question: [1.0, 0.0] for question in QUESTIONS}
    found = {text: list(range(8)) for text in asked} | dict(words or {})
    return Vectors("model", PLACES, passages, asked, {"words": found, "built-in": found})


def test_worst_first_and_never_a_final_question() -> None:
    misses = worst(QUESTIONS, vectors(), 10)
    assert [miss.question.id for miss in misses] == ["q003", "q004", "q002"]
    assert [miss.both for miss in misses] == [7, 3, 2]
    assert [miss.question.id for miss in worst(QUESTIONS, vectors(), 1)] == ["q003"]


def test_shows_the_answer_and_what_came_before_it() -> None:
    q003, q004, _ = worst(QUESTIONS, vectors(), 10)
    assert q004.answer == PLACES[2]
    assert q004.above == PLACES[:2]
    assert q003.answer == PLACES[6]
    assert q003.above == PLACES[:3]  # no more than three to read


def test_ranks_of_both_lists() -> None:
    [miss] = worst(QUESTIONS[3:4], vectors({"Question 4?": [3, 1, 0, 7, 2]}), 10)
    assert (miss.words, miss.meaning) == (5, 3)


def test_answer_that_was_not_found_at_all() -> None:
    far = [[1.0, 0.0]] * 60 + [[0.0, 1.0]]
    places = [Place("cd" * 32, at, at + 1) for at in range(60)] + [PLACES[2]]
    lists: dict[str, dict[str, list[int]]] = {"words": {"Question 4?": []}}
    saved = Vectors("model", places, far, {"Question 4?": [1.0, 0.0]}, lists)
    [miss] = worst(QUESTIONS[3:4], saved, 10)
    assert (miss.words, miss.meaning, miss.both) == (None, None, None)
    assert miss.answer == PLACES[2]
    assert miss.above == places[:3]


@pytest.mark.parametrize(
    ("words", "meaning", "both", "cause"),
    [
        (20, 1, 6, "merging"),  # one list had it higher than the merged list
        (1, 9, 2, "merging"),
        (None, 3, 9, "merging"),
        (6, 3, 3, "words"),  # merging lost nothing, so the lower list is to blame
        (3, 6, 3, "meaning"),
        (8, 4, 2, "words"),
        (None, 7, 7, "words"),
        (4, 4, 4, "meaning"),
        (None, None, None, "meaning"),
    ],
)
def test_cause_from_ranks(
    words: int | None, meaning: int | None, both: int | None, cause: str
) -> None:
    assert from_ranks(words, meaning, both) == cause


class Desk:
    def __init__(self, folder: Path) -> None:
        self.file = folder / "new" / "causes.csv"

    def sort(self, *answers: str) -> str:
        typed: Iterator[str] = iter(answers)
        screen: list[str] = []

        def ask(prompt: str) -> str:
            screen.append(prompt)
            try:
                return next(typed)
            except StopIteration:
                raise EOFError from None

        misses = worst(QUESTIONS, vectors(), 10)
        Sorter(SOURCES, misses, self.file, ask=ask, say=screen.append).run()
        return "\n".join(screen)

    def saved(self) -> list[list[str]]:
        return list(csv.reader(self.file.read_text().splitlines()))


def test_the_person_answers_two_questions(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    screen = desk.sort("y", "n", "y", "n", "n")
    assert desk.saved() == [
        ["id", "words", "meaning", "both", "cause"],
        ["q003", "7", "7", "7", "wrong label"],  # another passage answers it too
        ["q004", "3", "3", "3", "splitting"],
        ["q002", "2", "2", "2", "meaning"],
    ]
    assert "<[[passage 6]]>" in screen
    assert "The report, page 2" in screen
    assert screen.index("Question 3?") < screen.index("<passage 0>")
    # What the ranks say is not shown, so that it can't sway the person.
    assert "meaning" not in screen.split("All done")[0]
    assert "wrong label: 1" in screen


def test_can_stop_and_go_on_later(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    desk.sort("y", "n")  # stops inside the second one
    assert [row[0] for row in desk.saved()] == ["id", "q003"]
    screen = desk.sort("maybe", "n", "n", "y")
    assert "Question 3?" not in screen
    assert [(row[0], row[4]) for row in desk.saved()[1:]] == [
        ("q003", "wrong label"),
        ("q004", "meaning"),
        ("q002", "wrong label"),
    ]
    assert "All done" in desk.sort()
