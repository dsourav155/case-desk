"""Asks a person for questions and where their answers are.

Shows whole pages by number and suggests nothing, so the answer key isn't biased.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from casedesk.db.repo import Page
from casedesk.evals.gold import (
    WANTED,
    Group,
    Question,
    Span,
    add_question,
    overlap,
    read_gold,
    same,
)


@dataclass(frozen=True, slots=True)
class Source:
    sha256: str
    name: str
    pages: Sequence[Page]


def _number(typed: str, highest: int) -> int | None:
    number = int(typed) if re.fullmatch(r"[0-9]{1,6}", typed) else 0
    return number if 1 <= number <= highest else None


class Labeller:
    def __init__(
        self,
        sources: Sequence[Source],
        file: Path,
        group: Group,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        self._sources = sources
        self._file = file
        self._group: Group = group
        self._input = ask
        self._say = say

    def run(self) -> None:
        """Until an empty question, Ctrl-D or Ctrl-C. Each question is saved once finished."""
        try:
            while self._one_question():
                pass
        except (EOFError, KeyboardInterrupt):
            self._say("\nStopped. Finished questions are saved.")

    def _ask(self, prompt: str) -> str:
        return self._input(prompt).strip()

    def _one_question(self) -> bool:
        known = read_gold(self._file)
        done = sum(question.set == self._group for question in known)
        self._say(f"\n{self._group}: {done} of {WANTED[self._group]}")
        text = self._ask("Question (Enter to stop): ")
        if not text:
            return False
        if any(same(question.question) == same(text) for question in known):
            self._say("That question is already there.")
            return True
        spans = [] if self._group == "unanswerable" else self._places()
        if not spans and self._group != "unanswerable":
            self._say("Not saved: no place was marked.")
            return True
        number = max((int(question.id[1:]) for question in known), default=0) + 1
        question = Question(id=f"q{number:03}", set=self._group, question=text, spans=spans)
        add_question(self._file, question)
        self._say(f"Saved as {question.id}.")
        return True

    def _places(self) -> list[Span]:
        spans: list[Span] = []
        for number, source in enumerate(self._sources, 1):
            self._say(f"  {number}  {source.name}")
        while typed := self._ask(
            f"Document number (Enter {'to save' if spans else 'to give up'}): "
        ):
            document = _number(typed, len(self._sources))
            if document is None:
                self._say(f"Type a number from 1 to {len(self._sources)}.")
                continue
            source = self._sources[document - 1]
            if span := self._place(source, spans):
                spans.append(span)
                self._say("Kept. Add another place only if the answer needs both.")
        return spans

    def _place(self, source: Source, others: Sequence[Span]) -> Span | None:
        last = len(source.pages)
        while typed := self._ask(f"Page, 1 to {last} (Enter to go back): "):
            page = _number(typed, last)
            if page is None:
                self._say(f"Type a number from 1 to {last}.")
                continue
            self._show(source, page)
            while typed := self._ask(
                "Lines with the answer, like 12 or 12-15 (n next page, p previous, Enter to go back): "
            ):
                if typed in ("n", "p"):
                    page = min(last, max(1, page + (1 if typed == "n" else -1)))
                    self._show(source, page)
                    continue
                span = self._span(source, source.pages[page - 1], typed)
                if span is None:
                    self._say("Those lines aren't on this page, or they are empty.")
                elif overlap([*others, span]):
                    self._say("Part of that is marked already.")
                else:
                    self._say(f"\n{span.text}\n")
                    if self._ask("Keep this? (y/n): ").lower() == "y":
                        return span
        return None

    def _show(self, source: Source, page: int) -> None:
        self._say(f"\n--- {source.name}, page {page} ---")
        for number, line in enumerate(source.pages[page - 1].text.split("\n"), 1):
            self._say(f"{number:3}  {line}")

    def _span(self, source: Source, page: Page, typed: str) -> Span | None:
        lines = page.text.split("\n")
        first_typed, _, last_typed = typed.partition("-")
        first = _number(first_typed, len(lines))
        last = _number(last_typed or first_typed, len(lines))
        if first is None or last is None:
            return None
        before = sum(len(line) + 1 for line in lines[: first - 1])
        marked = "\n".join(lines[first - 1 : last])
        text = marked.strip()  # empty too when the last line comes before the first
        if not text:
            return None
        start = page.start_offset + before + marked.index(text)
        return Span(document_sha=source.sha256, start=start, end=start + len(text), text=text)
