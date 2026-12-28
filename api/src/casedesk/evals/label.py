"""Asks a person for questions and where their answers are, or to check drafted ones.

Never offers what our own retrieval finds, so the answer key isn't biased towards it.
"""

import re
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from casedesk.db.repo import Page
from casedesk.evals.gold import (
    WANTED,
    Group,
    Question,
    Span,
    add_question,
    next_id,
    overlap,
    read_gold,
    remove_question,
    same,
)


@dataclass(frozen=True, slots=True)
class Source:
    sha256: str
    name: str
    pages: Sequence[Page]

    @property
    def text(self) -> str:
        return "\n".join(page.text for page in self.pages)


def _number(typed: str, highest: int) -> int | None:
    number = int(typed) if re.fullmatch(r"[0-9]{1,6}", typed) else 0
    return number if 1 <= number <= highest else None


class _Desk:
    """What both ways of labelling share: finding pages and marking places."""

    def __init__(
        self,
        sources: Sequence[Source],
        file: Path,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        self._sources = sources
        self._file = file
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
        raise NotImplementedError

    def _choice(self, prompt: str, letters: str) -> str:
        """Asks until one of these letters is typed."""
        while (typed := self._ask(prompt).lower()) not in tuple(letters):
            pass
        return typed

    def _known(self, group: Group) -> list[Question]:
        known = read_gold(self._file)
        done = sum(question.set == group for question in known)
        self._say(f"\n{group}: {done} of {WANTED[group]}")
        return known

    def _is_known(self, text: str, known: Sequence[Question]) -> bool:
        found = any(same(question.question) == same(text) for question in known)
        if found:
            self._say("That question is already there.")
        return found

    def _save(
        self,
        known: Sequence[Question],
        group: Group,
        drafted: Literal["hand", "ai"],
        text: str,
        parts: list[list[Span]],
    ) -> None:
        if not parts and group != "unanswerable":
            self._say("Not saved: no place was marked.")
            return
        question = Question(
            id=next_id(known), set=group, drafted=drafted, question=text, parts=parts
        )
        add_question(self._file, question)
        self._say(f"Saved as {question.id}.")

    def _parts(self, parts: list[list[Span]]) -> list[list[Span]]:
        """Lets the person add places to the ones already there."""
        for number, source in enumerate(self._sources, 1):
            self._say(f"  {number}  {source.name}")
        while typed := self._ask(
            f"Document number (Enter {'to save' if parts else 'to give up'}): "
        ):
            document = _number(typed, len(self._sources))
            if document is None:
                self._say(f"Type a number from 1 to {len(self._sources)}.")
                continue
            source = self._sources[document - 1]
            span = self._place(source, [span for part in parts for span in part])
            if span is None:
                continue
            if (
                parts
                and self._choice(
                    "Is this the same answer in another place, or also needed? (s/a): ", "sa"
                )
                == "s"
            ):
                parts[-1].append(span)
            else:
                parts.append([span])
            self._say("Kept. If other places answer it too, add them.")
        return parts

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


class Labeller(_Desk):
    """The person writes the questions."""

    def __init__(
        self,
        sources: Sequence[Source],
        file: Path,
        group: Group,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        super().__init__(sources, file, ask=ask, say=say)
        self._group: Group = group

    def _one_question(self) -> bool:
        known = self._known(self._group)
        text = self._ask("Question (Enter to stop): ")
        if text and not self._is_known(text, known):
            parts = [] if self._group == "unanswerable" else self._parts([])
            self._save(known, self._group, "hand", text, parts)
        return bool(text)


class Reviewer(_Desk):
    """The person checks drafted questions one by one. Decided ones leave the drafts file."""

    def __init__(
        self,
        sources: Sequence[Source],
        file: Path,
        drafts: Path,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        super().__init__(sources, file, ask=ask, say=say)
        self._drafts = drafts

    def _one_question(self) -> bool:
        drafts = read_gold(self._drafts)
        if not drafts:
            self._say("No drafts are left.")
            return False
        draft = drafts[0]
        known = self._known(draft.set)
        self._say(f"Drafts left: {len(drafts)}\n\n{draft.question}\n")
        if text := self._wording(draft, known):
            checked = [[span for span in part if self._answers(span)] for part in draft.parts]
            parts = [part for part in checked if part]
            if draft.parts:
                self._say("\nAdd a place yourself, or press Enter.")
                parts = self._parts(parts)
            self._save(known, draft.set, draft.drafted, text, parts)
        remove_question(self._drafts, draft.id)
        return True

    def _wording(self, draft: Question, known: Sequence[Question]) -> str | None:
        """None if the question is rejected."""
        while True:
            typed = self._ask("Enter to keep it, type a better question, or x to reject: ")
            if typed.lower() == "x":
                return None
            if typed and len(typed) < 5:  # a slip, such as y
                continue
            text = typed or draft.question
            if not self._is_known(text, known):
                return text

    def _answers(self, span: Span) -> bool:
        source = next((s for s in self._sources if s.sha256 == span.document_sha), None)
        if source is None or source.text[span.start : span.end] != span.text:
            self._say("Skipped a place: its quote isn't in the stored text.")
            return False
        page = bisect_right([page.start_offset for page in source.pages], span.start)
        before = source.text[: span.start].split("\n")[-4:]
        after = source.text[span.end :].split("\n")[:4]
        self._say(f"\n--- {source.name}, page {page} ---")
        self._say("\n".join(before) + f"[[{span.text}]]" + "\n".join(after))
        return self._choice("\nDoes the part in [[ ]] answer the question? (y/n): ", "yn") == "y"
