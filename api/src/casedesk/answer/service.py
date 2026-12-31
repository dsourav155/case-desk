"""Answers a question from a workspace's documents, one checked sentence at a time."""

import logging
import time
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Literal

from casedesk.core.citations import Citation, Rejected, Sentence, check
from casedesk.core.evidence import Source, label_sources
from casedesk.db.repo import Document, Match, for_workspace
from casedesk.db.search import Pool, search
from casedesk.llm.client import ChatModel, Embedder, ModelError, Usage
from casedesk.llm.prompts import ANSWER_TOKENS, answer_messages

FOUND = 12  # more than are supplied, because a long passage may not fit
CLOSEST = 3
SAME_WORDS = 0.6  # of all the words in two sentences

log = logging.getLogger(__name__)

type Status = Literal["answered", "not_found", "incomplete"]


@dataclass(frozen=True, slots=True)
class Stage:
    name: Literal["searching", "reading", "writing"]


@dataclass(frozen=True, slots=True)
class Quote:
    document: Document
    page: int
    start: int  # in the document
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class Shown:
    ordinal: int
    text: str
    quotes: tuple[Quote, ...]


@dataclass(frozen=True, slots=True)
class Finished:
    status: Status
    closest: list[tuple[Match, Document]]  # only if nothing was found
    degraded: bool  # searched by words alone


@dataclass
class _Tally:
    """What happened, for the log: only counts and times."""

    started: float = field(default_factory=time.perf_counter)
    searched_ms: int | None = None
    first_ms: int | None = None
    sentences: int = 0
    repeated: int = 0
    rejected: Counter[str] = field(default_factory=Counter)

    def now(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)

    def write(self, status: Status, workspace_id: str, request_id: str) -> None:
        fields = {
            "request_id": request_id,
            "workspace_id": workspace_id,
            "result": status,
            "sentences": self.sentences,
            "repeated": self.repeated,
            "rejected": " ".join(f"{reason}:{n}" for reason, n in sorted(self.rejected.items())),
            "search_ms": self.searched_ms,
            "first_sentence_ms": self.first_ms,
            "total_ms": self.now(),
        }
        log.info("answer", extra=fields)


async def answer(
    pool: Pool,
    embedder: Embedder,
    model: ChatModel,
    workspace_id: str,
    question: str,
    *,
    request_id: str,
) -> AsyncGenerator[Stage | Shown | Finished]:
    """Read it inside `aclosing`, so that the model stops when the reader does.

    Raises ModelError only if no sentence was shown. Otherwise the answer is incomplete.
    """
    tally = _Tally()
    yield Stage("searching")
    results = await search(pool, embedder, workspace_id, question, limit=FOUND)
    async with pool.connection() as connection:
        repo = for_workspace(connection, workspace_id)
        documents = {
            document.id: document
            for document in await repo.get_documents([p.document_id for p in results.passages])
        }
        page_starts = await repo.get_page_starts([p.id for p in results.passages])
    # Not there: deleted since the search.
    found = [(p, documents[p.document_id]) for p in results.passages if p.document_id in documents]
    evidence = label_sources(
        Source(p.id, document.id, document.name, p.page, p.start_offset, p.text)
        for p, document in found
    )
    tally.searched_ms = tally.now()

    status: Status = "not_found"
    shown: list[Sentence] = []
    if evidence:
        yield Stage("reading")
        messages = answer_messages(question, evidence)
        try:
            async with aclosing(model.stream(messages, ANSWER_TOKENS)) as pieces:
                async for line in _lines(pieces):
                    if not line:
                        yield Stage("writing")
                        continue
                    checked = check(line, evidence)
                    if isinstance(checked, Rejected):
                        tally.rejected[checked.reason] += 1
                    elif checked and any(_repeats(checked, earlier) for earlier in shown):
                        tally.repeated += 1
                    elif checked:
                        shown.append(checked)
                        tally.first_ms = tally.first_ms or tally.now()
                        tally.sentences = len(shown)
                        quotes = [
                            _quote(citation, documents, page_starts)
                            for citation in checked.citations
                        ]
                        yield Shown(len(shown), checked.text, tuple(quotes))
            if shown:
                status = "answered"
        except ModelError:
            if not shown:
                raise
            log.warning("answer_cut_off", exc_info=True, extra={"request_id": request_id})
            status = "incomplete"
    tally.write(status, workspace_id, request_id)
    yield Finished(status, found[:CLOSEST] if status == "not_found" else [], results.degraded)


async def _lines(pieces: AsyncIterator[str | Usage]) -> AsyncIterator[str]:
    """An empty line when the first text arrives, then each line that isn't blank."""
    rest = ""
    started = False
    async for piece in pieces:
        if isinstance(piece, Usage):
            continue
        if not started:
            started = True
            yield ""
        *whole, rest = (rest + piece).split("\n")
        for line in whole:
            if line.strip():
                yield line
    if rest.strip():
        yield rest


def _quote(
    citation: Citation,
    documents: dict[str, Document],
    page_starts: dict[str, list[tuple[int, int]]],
) -> Quote:
    source = citation.source
    page = source.page  # where the passage starts; the quote may be on the next one
    for start, number in page_starts.get(source.passage_id, []):
        if start <= citation.start:
            page = number
    document = documents[source.document_id]
    return Quote(document, page, citation.start, citation.end, citation.text)


def _repeats(sentence: Sentence, earlier: Sentence) -> bool:
    """Nearly the same words, and no quote that wasn't already shown with them.

    The words alone aren't enough: "the left engine failed" and "the right engine failed" are
    different facts.
    """
    known = {_words(citation.text) for citation in earlier.citations}
    if any(_words(citation.text) not in known for citation in sentence.citations):
        return False
    new, old = set(_words(sentence.text)), set(_words(earlier.text))
    return len(new & old) >= SAME_WORDS * len(new | old)


def _words(text: str) -> tuple[str, ...]:
    kept = "".join(c if c.isalnum() else " " for c in text.casefold())
    return tuple(kept.split())
