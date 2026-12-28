from collections.abc import Iterator
from pathlib import Path

import pytest

from casedesk.db.repo import Page
from casedesk.evals.gold import Question, Span, add_question, read_gold
from casedesk.evals.label import Reviewer, Source

ONE = "Header\nline two\nline three\nThe crew saw ice on\nthe wings. More\nline six\nline seven"
TWO = "Oil pressure\nfell to zero."
TEXT = f"{ONE}\n{TWO}"
SHA = "ab" * 32
SOURCES = [Source(SHA, "First report", [Page(1, 0, ONE), Page(2, len(ONE) + 1, TWO)])]


def span(text: str) -> Span:
    start = TEXT.index(text)
    return Span(document_sha=SHA, start=start, end=start + len(text), text=text)


ICE, OIL, LAST = span("crew saw ice on\nthe wings."), span("Oil pressure"), span("line seven")


def draft(number: int, *places: Span) -> Question:
    return Question(
        id=f"q{number:03}",
        set="tune" if places else "unanswerable",
        drafted="ai",
        question=f"Draft {number}?",
        parts=[list(places)] if places else [],
    )


class Desk:
    def __init__(self, folder: Path) -> None:
        self.gold = folder / "gold.jsonl"
        self.drafts = folder / "drafts.jsonl"

    def review(self, *answers: str) -> str:
        typed: Iterator[str] = iter(answers)
        screen: list[str] = []

        def ask(prompt: str) -> str:
            screen.append(prompt)
            try:
                return next(typed)
            except StopIteration:
                raise EOFError from None

        Reviewer(SOURCES, self.gold, self.drafts, ask=ask, say=screen.append).run()
        return "\n".join(screen)

    def saved(self) -> list[tuple[str, str, list[str]]]:
        return [(q.id, q.question, [place.text for place in q.spans]) for q in read_gold(self.gold)]

    def left(self) -> list[str]:
        return [question.question for question in read_gold(self.drafts)]


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    desk = Desk(tmp_path)
    add_question(desk.drafts, draft(1, ICE, OIL))
    add_question(desk.drafts, draft(2, LAST))
    return desk


def test_accept_as_it_is(desk: Desk) -> None:
    screen = desk.review("", "y", "y", "")
    assert desk.saved() == [("q001", "Draft 1?", [ICE.text, OIL.text])]
    assert len(read_gold(desk.gold)[0].parts) == 1
    assert read_gold(desk.gold)[0].drafted == "ai"
    assert desk.left() == ["Draft 2?"]
    assert "First report, page 1" in screen
    assert "First report, page 2" in screen


def test_the_place_is_shown_marked_with_the_lines_around_it(desk: Desk) -> None:
    screen = desk.review("")
    assert "The [[crew saw ice on\nthe wings.]] More\nline six" in screen
    assert "Header" in screen


def test_reword_the_question(desk: Desk) -> None:
    desk.review("  why ice?  ", "y", "n", "")
    assert desk.saved() == [("q001", "why ice?", [ICE.text])]


def test_a_slip_is_not_taken_as_a_new_question(desk: Desk) -> None:
    desk.review("y", "", "y", "y", "")
    assert desk.saved() == [("q001", "Draft 1?", [ICE.text, OIL.text])]


def test_a_place_can_be_refused(desk: Desk) -> None:
    desk.review("", "n", "y", "")
    assert desk.saved() == [("q001", "Draft 1?", [OIL.text])]


def test_only_y_or_n_decides(desk: Desk) -> None:
    desk.review("", "", "yes please", "y", "n", "")
    assert desk.saved() == [("q001", "Draft 1?", [ICE.text])]


def test_reject(desk: Desk) -> None:
    desk.review("x", "x")
    assert desk.saved() == []
    assert desk.left() == []


def test_every_place_refused_and_none_added_is_a_rejection(desk: Desk) -> None:
    screen = desk.review("", "n", "n", "")
    assert desk.saved() == []
    assert desk.left() == ["Draft 2?"]
    assert "Not saved" in screen


def test_a_better_place_can_be_marked_by_hand(desk: Desk) -> None:
    desk.review("", "n", "n", "1", "1", "2", "y", "")
    assert desk.saved() == [("q001", "Draft 1?", ["line two"])]


def test_a_place_can_be_added(desk: Desk) -> None:
    desk.review("", "y", "n", "1", "1", "2", "y", "s", "")
    assert desk.saved() == [("q001", "Draft 1?", [ICE.text, "line two"])]


def test_stopping_halfway_keeps_the_draft_for_later(desk: Desk) -> None:
    desk.review("", "y")
    assert desk.saved() == []
    assert desk.left() == ["Draft 1?", "Draft 2?"]
    desk.review("", "y", "y", "", "", "y", "")
    assert [question for _, question, _ in desk.saved()] == ["Draft 1?", "Draft 2?"]
    assert "No drafts" in desk.review()


def test_question_that_is_already_there_must_be_reworded_or_rejected(desk: Desk) -> None:
    add_question(desk.gold, draft(7, LAST).model_copy(update={"question": "draft 1?"}))
    screen = desk.review("", "Other words?", "y", "y", "")
    assert "already" in screen
    assert [(id, question) for id, question, _ in desk.saved()] == [
        ("q007", "draft 1?"),
        ("q008", "Other words?"),
    ]


def test_unanswerable_draft_has_no_places_to_check(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    add_question(desk.drafts, draft(1))
    desk.review("")
    assert desk.saved() == [("q001", "Draft 1?", [])]


@pytest.mark.parametrize(
    "wrong",
    [
        ICE.model_copy(update={"start": ICE.start + 1, "end": ICE.end + 1}),
        ICE.model_copy(update={"document_sha": "cd" * 32}),
    ],
)
def test_quote_that_is_not_in_the_text_is_never_offered(tmp_path: Path, wrong: Span) -> None:
    desk = Desk(tmp_path)
    add_question(desk.drafts, draft(1, wrong, OIL))
    screen = desk.review("", "y", "")
    assert desk.saved() == [("q001", "Draft 1?", [OIL.text])]
    assert "isn't in the stored text" in screen
