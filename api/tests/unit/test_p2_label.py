import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from casedesk.db.repo import Page
from casedesk.evals.gold import BadGoldFile, Group, Question, Span, add_question, read_gold
from casedesk.evals.label import Labeller, Source

ONE = ["Heading", "", "  The crew saw ice", "on the wings.  ", "The end"]
TWO = ["Oil pressure", "fell to zero."]
PAGES = [Page(1, 0, "\n".join(ONE)), Page(2, len("\n".join(ONE)) + 1, "\n".join(TWO))]
TEXT = "\n".join(page.text for page in PAGES)
SHA = "ab" * 32
OTHER = Source("cd" * 32, "Other report", [Page(1, 0, "Something else")])
SOURCES = [Source(SHA, "First report", PAGES), OTHER]


class Person:
    """Types the prepared answers, then presses Ctrl-D."""

    def __init__(self, *answers: str) -> None:
        self._answers: Iterator[str] = iter(answers)
        self.screen = ""

    def ask(self, prompt: str) -> str:
        self.screen += prompt
        try:
            return next(self._answers)
        except StopIteration:
            raise EOFError from None

    def say(self, text: str) -> None:
        self.screen += text + "\n"


def texts(question: Question) -> list[list[str]]:
    return [[span.text for span in part] for part in question.parts]


def label(file: Path, *answers: str, group: Group = "tune") -> tuple[list[Question], str]:
    person = Person(*answers)
    Labeller(SOURCES, file, group, ask=person.ask, say=person.say).run()
    return read_gold(file), person.screen


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / "eval" / "gold.jsonl"


def test_saved_positions_give_back_the_marked_text(file: Path) -> None:
    [question], screen = label(file, "What was on the wings?", "1", "1", "3-4", "y", "", "")
    assert (question.id, question.set) == ("q001", "tune")
    assert question.question == "What was on the wings?"
    [span] = question.spans
    assert span.document_sha == SHA
    assert TEXT[span.start : span.end] == span.text == "The crew saw ice\non the wings."
    assert " 3    The crew saw ice" in screen


def test_second_page_counts_from_the_start_of_the_document(file: Path) -> None:
    [question], _ = label(file, "How low?", "1", "2", "2", "y", "", "")
    [span] = question.spans
    assert TEXT[span.start : span.end] == span.text == "fell to zero."


def test_answer_in_two_places_and_moving_between_pages(file: Path) -> None:
    [question], _ = label(
        file, "Q?", "1", "2", "p", "1", "y", "1", "1", "n", "1-2", "y", "a", "", ""
    )
    assert texts(question) == [["Heading"], ["Oil pressure\nfell to zero."]]


def test_same_answer_somewhere_else_is_another_place_not_another_part(file: Path) -> None:
    first = ("1", "1", "1", "y", "1", "1", "3", "y", "?", "s")
    second = ("1", "1", "5", "y", "a", "1", "2", "1", "y", "s", "", "")
    [question], screen = label(file, "Q?", *first, *second)
    assert texts(question) == [["Heading", "The crew saw ice"], ["The end", "Oil pressure"]]
    assert screen.count("also needed") >= 3  # asked again after "?"


@pytest.mark.parametrize("wrong", ["0", "6", "4-3", "3-9", "x", "1-2-3", "2", "-1", "²"])
def test_wrong_lines_are_asked_again(file: Path, wrong: str) -> None:
    [question], _ = label(file, "Q?", "1", "1", wrong, "1", "y", "", "")
    assert [span.text for span in question.spans] == ["Heading"]


def test_wrong_document_and_page_are_asked_again(file: Path) -> None:
    [question], _ = label(file, "Q?", "0", "3", "x", "1", "0", "3", "x", "1", "1", "y", "", "")
    assert [span.text for span in question.spans] == ["Heading"]


def test_no_page_before_the_first_or_after_the_last(file: Path) -> None:
    [question], _ = label(file, "Q?", "1", "1", "p", "n", "n", "1", "y", "", "")
    assert [span.text for span in question.spans] == ["Oil pressure"]


def test_a_mark_can_be_taken_back(file: Path) -> None:
    [question], screen = label(file, "Q?", "1", "1", "3", "n", "1", "y", "", "")
    assert [span.text for span in question.spans] == ["Heading"]
    assert "The crew saw ice" in screen


def test_same_place_cannot_count_twice(file: Path) -> None:
    answers = ("1", "1", "3-4", "y", "1", "1", "4-5", "5", "y", "s", "", "")
    [question], _ = label(file, "Q?", *answers)
    assert [span.text for span in question.spans] == [
        "The crew saw ice\non the wings.",
        "The end",
    ]


def test_question_without_a_mark_is_not_saved(file: Path) -> None:
    questions, screen = label(file, "Q?", "", "")
    assert questions == []
    assert "Not saved" in screen


def test_stopping_halfway_keeps_only_finished_questions(file: Path) -> None:
    questions, _ = label(file, "First?", "1", "1", "1", "y", "", "Second?", "1", "1", "1", "y")
    assert [question.question for question in questions] == ["First?"]


def test_going_on_later(file: Path) -> None:
    label(file, "First?", "1", "1", "1", "y", "", "")
    questions, screen = label(file, "first? ", "Second?", "1", "1", "1", "y", "", "", group="final")
    assert [(q.id, q.set, q.question) for q in questions] == [
        ("q001", "tune", "First?"),
        ("q002", "final", "Second?"),
    ]
    assert "already" in screen
    assert "final: 0 of 30" in screen


def test_unanswerable_question_asks_for_no_place(file: Path) -> None:
    [question], screen = label(file, "Who won the cup?", "", group="unanswerable")
    assert question.spans == []
    assert question.set == "unanswerable"
    assert "unanswerable: 1 of 10" in screen


def test_file_is_plain_lines_and_keeps_what_is_there(file: Path) -> None:
    label(file, "Café?", "1", "1", "1", "y", "", "")
    file.write_text(file.read_text().rstrip("\n"))  # as some editors leave it
    label(file, "Two?", "1", "1", "1", "y", "", "")
    first, second = file.read_text().splitlines()
    assert json.loads(first) == {
        "id": "q001",
        "set": "tune",
        "drafted": "hand",
        "question": "Café?",
        "parts": [[{"document_sha": SHA, "start": 0, "end": 7, "text": "Heading"}]],
    }
    assert "Café" in first
    assert json.loads(second)["id"] == "q002"


def test_number_of_a_deleted_question_is_not_a_problem(file: Path) -> None:
    for text in ("One?", "Two?", "Three?"):
        label(file, text, "1", "1", "1", "y", "", "")
    file.write_text("".join(file.read_text().splitlines(keepends=True)[1:]))
    questions, _ = label(file, "Four?", "1", "1", "1", "y", "", "")
    assert [question.id for question in questions] == ["q002", "q003", "q004"]


SPAN = {"document_sha": SHA, "start": 0, "end": 3, "text": "One"}
GOOD = {"id": "q001", "set": "tune", "drafted": "hand", "question": "Q?", "parts": [[SPAN]]}
OTHER_GOOD = GOOD | {"id": "q002", "question": "Another?"}


def test_the_file_says_who_drafted_a_final_question(file: Path) -> None:
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(GOOD | {"set": "final", "drafted": "ai"}) + "\n")
    [question] = read_gold(file)
    assert (question.set, question.drafted) == ("final", "ai")


@pytest.mark.parametrize(
    "change",
    [
        {"parts": []},
        {"parts": [[]]},
        {"parts": [[SPAN], []]},
        {"drafted": "robot"},
        {"set": "unanswerable"},
        {"set": "test"},
        {"question": " "},
        {"parts": [[SPAN | {"end": 0}]]},
        {"parts": [[SPAN | {"end": 4}]]},
        {"parts": [[SPAN | {"start": -1}]]},
        {"parts": [[SPAN | {"document_sha": "x"}]]},
        {"parts": [[SPAN, SPAN]]},
        {"parts": [[SPAN], [SPAN]]},
        {"extra": 1},
    ],
)
def test_mistakes_in_the_file_are_found(file: Path, change: dict[str, object]) -> None:
    file.parent.mkdir()
    file.write_text(json.dumps(GOOD) + "\n" + json.dumps(OTHER_GOOD | change) + "\n")
    with pytest.raises(BadGoldFile, match="line 2"):
        read_gold(file)


def test_places_side_by_side_are_fine(file: Path) -> None:
    file.parent.mkdir()
    file.write_text(json.dumps(GOOD) + "\n" + json.dumps(OTHER_GOOD) + "\n")
    assert len(read_gold(file)) == 2
    file.write_text(json.dumps(GOOD | {"parts": [[SPAN | {"start": 3, "end": 6}, SPAN]]}))
    assert len(read_gold(file)) == 1


def test_same_id_or_question_twice_is_found(file: Path) -> None:
    file.parent.mkdir()
    for change in ({"question": "Other?"}, {"id": "q002"}):
        file.write_text(json.dumps(GOOD) + "\n" + json.dumps(GOOD | change) + "\n")
        with pytest.raises(BadGoldFile, match="line 2"):
            read_gold(file)


def test_question_added_reads_back(file: Path) -> None:
    span = Span(document_sha=SHA, start=2, end=5, text="abc")
    question = Question(id="q001", set="final", drafted="hand", question="Q?", parts=[[span]])
    add_question(file, question)
    assert read_gold(file) == [question]
