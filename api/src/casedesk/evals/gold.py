"""The answer key: questions, and where in the documents their answers are.

Answers are positions in the stored text, not passages, so they survive a change of splitter.
An answer has one or more parts that are all needed. Each part lists every place that says it;
finding any one of them is enough.
"""

from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

type Group = Literal["tune", "final", "unanswerable"]
WANTED: dict[Group, int] = {"tune": 30, "final": 30, "unanswerable": 10}


class BadGoldFile(Exception):
    pass


class Span(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_sha: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: int = Field(ge=0)
    end: int
    text: str = Field(min_length=1)  # only to notice when the positions no longer fit

    @model_validator(mode="after")
    def _text_fits(self) -> Self:
        if self.end - self.start != len(self.text):
            raise ValueError("the text is not as long as the positions say")
        return self


def overlap(spans: Sequence[Span]) -> bool:
    places = sorted((span.document_sha, span.start, span.end) for span in spans)
    return any(a[0] == b[0] and b[1] < a[2] for a, b in pairwise(places))


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^q\d{3}$")
    set: Group
    drafted: Literal["hand", "ai"]  # drafts by AI were each checked by a person
    question: str = Field(pattern=r"\S")
    parts: list[Annotated[list[Span], Field(min_length=1)]]

    @property
    def spans(self) -> list[Span]:
        return [span for part in self.parts for span in part]

    @model_validator(mode="after")
    def _spans_fit(self) -> Self:
        if (self.set == "unanswerable") == bool(self.parts):
            raise ValueError("every question has an answer, except the unanswerable ones")
        if self.set == "final" and self.drafted != "hand":
            raise ValueError("final questions are written by hand")
        if overlap(self.spans):
            raise ValueError("two places overlap")
        return self


def same(question: str) -> str:
    """Two questions with the same result here are the same question."""
    return " ".join(question.lower().split())


def read_gold(file: Path) -> list[Question]:
    """All questions. None if the file doesn't exist yet."""
    if not file.exists():
        return []
    questions: list[Question] = []
    for number, line in enumerate(file.read_text(encoding="utf-8").split("\n"), 1):
        if not line:
            continue
        try:
            question = Question.model_validate_json(line)
        except ValidationError as error:
            raise BadGoldFile(f"{file}, line {number}: {error}") from None
        for other in questions:
            if other.id == question.id or same(other.question) == same(question.question):
                raise BadGoldFile(f"{file}, line {number}: same id or question as {other.id}")
        questions.append(question)
    return questions


def next_id(questions: Sequence[Question]) -> str:
    return f"q{max((int(question.id[1:]) for question in questions), default=0) + 1:03}"


def remove_question(file: Path, id: str) -> None:
    """The rest is written beside the file first, so a crash can't lose it."""
    rest = [question for question in read_gold(file) if question.id != id]
    new = file.with_suffix(".new")
    new.write_text("".join(q.model_dump_json() + "\n" for q in rest), encoding="utf-8")
    new.replace(file)


def add_question(file: Path, question: Question) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    old = file.read_bytes() if file.exists() else b""
    with file.open("a", encoding="utf-8", newline="\n") as out:
        out.write(("\n" if old and not old.endswith(b"\n") else "") + question.model_dump_json())
        out.write("\n")
