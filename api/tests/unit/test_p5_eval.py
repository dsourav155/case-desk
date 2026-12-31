import json
from pathlib import Path
from typing import Any

import pytest

from casedesk.db.repo import Page
from casedesk.evals.answers import (
    JUDGED,
    Judge,
    Kept,
    KeptQuote,
    KeptSentence,
    questions,
    read_kept,
    report,
    to_judge,
)
from casedesk.evals.gold import BadGoldFile
from casedesk.evals.label import Source

EVAL = Path(__file__).parents[3] / "eval"
SHA = "a" * 64
TEXT = "The runway was wet. The captain was tired that night."


def quote(text: str) -> KeptQuote:
    start = TEXT.index(text)
    return KeptQuote(document_sha=SHA, page=1, start=start, end=start + len(text), text=text)


def kept(id: str, kind: Any = "answerable", *said: str, **changes: Any) -> Kept:
    values: dict[str, Any] = {
        "id": id,
        "kind": kind,
        "question": "Why?",
        "model": "@cf/x/small",
        "status": "answered" if said else "not_found",
        "sentences": [KeptSentence(text=f"S: {t}", quotes=[quote(t)]) for t in said],
        "rejected": {},
        "neurons": 30,
        "first_ms": 1000 if said else None,
        "total_ms": 2000,
        "raw": "",
    }
    return Kept(**values | changes)


def test_the_questions_are_the_agreed_ones() -> None:
    asked = questions(EVAL / "gold.jsonl", EVAL / "not-known.json")
    count = {
        kind: sum(q.kind == kind for q in asked) for kind in ("answerable", "extra", "unanswerable")
    }
    assert count == {"answerable": 20, "extra": 10, "unanswerable": 10}
    assert [q.id for q in asked if q.kind == "not_known"] == [f"n{n}" for n in range(1, 7)]
    assert len({q.id for q in asked}) == 46


def write(folder: Path, name: str, *answers: Kept) -> None:
    (folder / f"{name}.jsonl").write_text("".join(k.model_dump_json() + "\n" for k in answers))


def gold(folder: Path) -> Path:
    """In its own folder: every .jsonl beside the answers would count as a model."""
    span = {"document_sha": SHA, "start": 4, "end": 18, "text": TEXT[4:18]}
    lines = [
        {"id": f"q00{n}", "set": "final", "drafted": "ai", "question": f"Q{n}", "parts": [[span]]}
        for n in (1, 2)
    ]
    file = folder / "gold" / "gold.jsonl"
    file.parent.mkdir()
    file.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return file


def test_the_table(tmp_path: Path) -> None:
    write(
        tmp_path,
        "small",
        kept("q001", "answerable", "runway was wet", rejected={"quote": 2, "shape": 1}),
        kept("q002", "answerable", "captain was tired", first_ms=3000),  # another place
        kept("q003", "extra", "captain was tired", neurons=9999),  # only for judging
        kept("q004", "unanswerable"),
        kept("q005", "unanswerable", "runway was wet"),
        kept("n1", "not_known", status="error", neurons=0),
    )
    rows = [
        [cell.strip() for cell in line.split("|")[1:-1]]
        for line in report(tmp_path, gold(tmp_path)).splitlines()
    ]
    assert rows[0] == ["", "small"]
    assert dict(rows[2:]) == {
        "Answerable: answered": "2 of 2",
        "Answerable: quotes a marked place": "1 of 2",
        "Unanswerable: refused": "1 of 2",
        "Not known: says something (read them)": "0 of 1",
        "Lines that passed the check": "3 of 6",
        "Lines refused, by reason": "quote 2, shape 1",
        "Failed or cut off": "1 of 5",
        "Neurons per question": "24",
        "Median time to first sentence": "1.0 s",
        "Median time to the end": "2.0 s",
    }


def test_the_same_place_in_another_document_does_not_count(tmp_path: Path) -> None:
    answer = kept("q001", "answerable", "runway was wet")
    answer.sentences[0].quotes[0].document_sha = "b" * 64
    write(tmp_path, "small", answer)
    assert "| Answerable: quotes a marked place | 0 of 1 |" in report(tmp_path, gold(tmp_path))


def test_no_answers_yet(tmp_path: Path) -> None:
    assert "no answers" in report(tmp_path, gold(tmp_path))


def test_a_damaged_file_is_not_skipped(tmp_path: Path) -> None:
    (tmp_path / "x.jsonl").write_text('{"id": "q1"}\n')
    with pytest.raises(BadGoldFile):
        read_kept(tmp_path / "x.jsonl")


def test_sentences_to_judge_are_spread_evenly() -> None:
    few = [
        kept("q001", "answerable", "runway", "captain"),
        kept("q002"),
        kept("n1", "extra", "wet"),
    ]
    assert [(k.id, n) for k, n in to_judge(few)] == [("q001", 0), ("q001", 1), ("n1", 0)]
    many = to_judge([kept(f"q{n:03}", "answerable", "runway", "captain") for n in range(50)])
    assert len(many) == len({(k.id, n) for k, n in many}) == JUDGED
    assert (many[0][0].id, many[-1][0].id) == ("q000", "q049")


def judge(file: Path, *typed: str) -> str:
    said: list[str] = []
    keys = iter(typed)

    def ask(_: str) -> str:
        try:
            return next(keys)
        except StopIteration:
            raise EOFError from None

    source = Source(SHA, "Report", [Page(1, 0, TEXT)])
    answers = [kept("q001", "answerable", "runway was wet", "captain was tired")]
    Judge([source], answers, file, ask=ask, say=said.append).run()
    return "\n".join(said)


def test_judging_is_saved_and_goes_on(tmp_path: Path) -> None:
    file = tmp_path / "judged.csv"
    first = judge(file, "x", "", "S")
    assert "The [[runway was wet]]. The" in first
    assert "Report, page 1" in first
    assert "Judged 1 of 2: supported 1, partly 0, not 0" in first
    second = judge(file, "p")
    assert "runway was wet]]" not in second  # done already
    assert "Judged 2 of 2: supported 1, partly 1, not 0" in second
    assert file.read_text() == "question,sentence,verdict\nq001,1,supported\nq001,2,partly\n"


def test_judging_needs_the_same_documents(tmp_path: Path) -> None:
    answers = [kept("q001", "answerable", "runway was wet")]
    other = Source(SHA, "Report", [Page(1, 0, "Something else")])
    with pytest.raises(BadGoldFile):
        Judge([other], answers, tmp_path / "x.csv", ask=lambda _: "s", say=lambda _: None).run()
