"""Answers a question from a workspace's documents, one checked sentence at a time.

The assistant may use live items from the hub too.

A full answer is saved, and copied for the next person who asks the same thing.
"""

import asyncio
import hashlib
import json
import logging
import time
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from contextlib import aclosing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Literal

import psycopg

from casedesk.answer import assistant
from casedesk.answer.assistant import Assistant, Found, as_evidence
from casedesk.answer.hub import Hub, LiveItems
from casedesk.core.citations import Citation, Rejected, Sentence, check
from casedesk.core.evidence import MAX_BYTES, Evidence, LiveItem, Source
from casedesk.core.ids import new_id
from casedesk.core.loop import Step
from casedesk.core.policy import Mode, Policy
from casedesk.db.audit import add_audit
from casedesk.db.repo import (
    Document,
    Match,
    NewAnswer,
    Repo,
    SavedAnswer,
    SavedLiveQuote,
    SavedQuote,
    SavedSentence,
    SavedStep,
    for_workspace,
)
from casedesk.db.search import Pool, search
from casedesk.db.usage import most
from casedesk.llm.client import TRIES, ChatModel, Embedder, ModelError, Usage
from casedesk.llm.prompts import ANSWER, ANSWER_TOKENS, VERSION, answer_messages

FOUND = 12  # more than are supplied, because a long passage may not fit
CLOSEST = 3
SAME_WORDS = 0.6  # of all the words in two sentences

log = logging.getLogger(__name__)

type Status = Literal["answered", "not_found", "incomplete"]


@dataclass(frozen=True, slots=True)
class Asker:
    user_id: str
    keep: timedelta | None  # how long to keep the answer. None: a sample, kept until replaced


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
class LiveQuote:
    title: str
    url: str
    fetched_at: datetime
    text: str


@dataclass(frozen=True, slots=True)
class Shown:
    ordinal: int
    text: str
    quotes: tuple[Quote | LiveQuote, ...]


@dataclass(frozen=True, slots=True)
class Finished:
    status: Status
    # Only if nothing was found. Last: where each further page of the passage starts, and its number.
    closest: list[tuple[Match, Document, list[tuple[int, int]]]]
    degraded: bool  # searched by words alone
    answer_id: str | None  # None: not saved, because a document was deleted or saving failed
    cached: bool  # a copy of an earlier answer
    rejected: dict[str, int] = field(default_factory=dict)  # lines left out, by reason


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

    def write(self, status: Status, workspace_id: str, request_id: str, *, cached: bool) -> None:
        fields = {
            "request_id": request_id,
            "workspace_id": workspace_id,
            "result": status,
            "sentences": self.sentences,
            "repeated": self.repeated,
            "rejected": " ".join(f"{reason}:{n}" for reason, n in sorted(self.rejected.items())),
            "cached": cached,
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
    asker: Asker,
    question: str,
    *,
    request_id: str,
    mode: Mode = "documents",
    hub: Hub | None = None,
) -> AsyncGenerator[Stage | Step | Shown | Finished]:
    """Read it inside `aclosing`, so that the model stops when the reader does.

    Raises ModelError only if no sentence was shown. Otherwise the answer is incomplete.
    If the reader leaves before the end, nothing is saved but the audit row.
    Give a hub only if the workspace may use it.
    """
    policy = Policy(mode, hub=hub is not None)  # first, so that nothing read later can change it
    tally = _Tally()
    answer_id = new_id()
    end = None  # no limit but the model's own
    if mode == "assistant":
        end = asyncio.get_running_loop().time() + assistant.SECONDS
    status: Status
    yield Stage("searching")
    async with pool.connection() as connection:
        # First and by itself, so a question leaves its row however the answer ends.
        await add_audit(
            connection, workspace_id, asker.user_id, "ask", answer_id, "accepted", request_id
        )
        repo = for_workspace(connection, workspace_id)
        # Read before the search. If a document is added meanwhile, the answer is filed under the
        # old version, where nobody looks any more.
        key = _key(workspace_id, await repo.get_content_version(), question, model.name)
        reused = None
        if mode == "documents":
            reused = await _reuse(connection, repo, key, answer_id, asker, question, model.name)
    if reused is not None:
        status = "answered" if reused else "not_found"
        tally.first_ms, tally.sentences = tally.now() if reused else None, len(reused)
        for sentence in reused:
            yield sentence
        tally.write(status, workspace_id, request_id, cached=True)
        yield Finished(status, [], degraded=False, answer_id=answer_id, cached=True)
        return

    degraded = False

    async def look_up(query: str) -> list[Found]:
        nonlocal degraded
        results = await search(pool, embedder, workspace_id, query, limit=FOUND)
        degraded = degraded or results.degraded
        async with pool.connection() as connection:
            repo = for_workspace(connection, workspace_id)
            found = await repo.get_documents([p.document_id for p in results.passages])
        documents = {document.id: document for document in found}
        # Not there: deleted since the search.
        return [
            (p, documents[p.document_id]) for p in results.passages if p.document_id in documents
        ]

    steps: list[Step] = []
    shown_documents: set[str] = set()
    evidence: Mapping[str, Evidence]
    if policy.names:
        live = LiveItems(hub, policy.hub_ids) if hub else None
        helper = Assistant(model, question, look_up, policy, live=live)
        async with aclosing(helper.steps()) as taken:
            async for step in taken:
                steps.append(step)
                _log_step(step, workspace_id, request_id)
                yield step
        found, shown_documents = helper.found, helper.shown_documents
        evidence = helper.evidence
    else:
        found = await look_up(question)
        evidence = as_evidence(found)
    documents = {document.id: document for _, document in found}
    async with pool.connection() as connection:
        repo = for_workspace(connection, workspace_id)
        page_starts = await repo.get_page_starts([passage.id for passage, _ in found])
    tally.searched_ms = tally.now()

    status = "not_found"
    could_not = ("failed", "unavailable", "timed_out")
    if not evidence and any(step.outcome in could_not for step in steps):
        status = "incomplete"  # it could not look everywhere, so it can't say that nothing is there
    shown: list[Sentence] = []
    kept: list[SavedSentence] = []
    if evidence:
        yield Stage("reading")
        messages = answer_messages(question, evidence)
        try:
            async with aclosing(model.stream(messages, ANSWER_TOKENS)) as pieces:
                async for line in _lines(_until(end, pieces)):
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
                        quotes = tuple(_quote(c, page_starts) for c in checked.citations)
                        kept.append(SavedSentence(checked.text, quotes))
                        yield _show(len(kept), kept[-1], documents)
            if shown:
                status = "answered"
        except ModelError:
            if not shown:
                raise
            log.warning("answer_cut_off", exc_info=True, extra={"request_id": request_id})
            status = "incomplete"
    new = NewAnswer(
        id=answer_id,
        user_id=asker.user_id,
        question=question,
        status=status,
        model=model.name,
        sentences=kept,
        document_ids=sorted(
            {s.document_id for s in evidence.values() if isinstance(s, Source)} | shown_documents
        ),
        cache_key=key
        if _reusable(status, asker) and not degraded and mode == "documents"
        else None,
        keep=asker.keep,
        mode=mode,
        steps=[SavedStep(**asdict(step)) for step in steps],
    )
    try:
        async with pool.connection() as connection:
            repo = for_workspace(connection, workspace_id)
            if tally.first_ms is not None:
                await repo.note_first_sentence(request_id, tally.first_ms)
            saved = await repo.save_answer(new)
    except psycopg.OperationalError:  # the reader has the whole answer, so it isn't a failure
        log.warning("answer_not_saved", exc_info=True, extra={"request_id": request_id})
        saved = False
    tally.write(status, workspace_id, request_id, cached=False)
    closest = [(p, d, page_starts.get(p.id, [])) for p, d in found[:CLOSEST]]
    yield Finished(
        status,
        closest if status == "not_found" else [],
        degraded,
        answer_id if saved else None,
        cached=False,
        rejected=dict(tally.rejected),
    )


def most_for_answer(model: str) -> int:
    """Neurons that must be left before a question is taken on."""
    size = MAX_BYTES + len(ANSWER)
    return TRIES * most(model, "answer", size, ANSWER_TOKENS)


async def is_ready(
    connection: psycopg.AsyncConnection, workspace_id: str, question: str, model: str
) -> bool:
    """Whether it is one of the suggested questions. Their answers are saved, so they are free."""
    repo = for_workspace(connection, workspace_id)
    key = _key(workspace_id, await repo.get_content_version(), question, model)
    return await repo.has_sample(key)


def _reusable(status: str, asker: Asker) -> bool:
    """The next try may find something, so "not found" is only reused if it was made a sample."""
    return status == "answered" or (status == "not_found" and asker.keep is None)


def _key(workspace_id: str, content_version: int, question: str, model: str) -> bytes:
    """The same for questions that must get the same answer."""
    asked = " ".join(question.casefold().split()).rstrip(" ?.!,")
    parts = [workspace_id, content_version, asked, model, VERSION]
    return hashlib.sha256(json.dumps(parts).encode()).digest()


async def _reuse(
    connection: psycopg.AsyncConnection,
    repo: Repo,
    key: bytes,
    answer_id: str,
    asker: Asker,
    question: str,
    model: str,
) -> list[Shown] | None:
    """Copies an earlier answer for this asker. Its sentences passed the check back then."""
    async with connection.transaction():
        earlier = await repo.find_reusable(key)
        if earlier is None:
            return None
        copy = NewAnswer(
            id=answer_id,
            user_id=asker.user_id,
            question=question,  # in the asker's own words
            status=earlier.status,
            model=model,
            sentences=earlier.sentences,
            document_ids=earlier.document_ids,
            cache_key=key if _reusable(earlier.status, asker) else None,
            keep=asker.keep,
        )
        if not await repo.save_answer(copy):
            return None
        return await show_saved(repo, earlier)


async def show_saved(repo: Repo, saved: SavedAnswer) -> list[Shown]:
    """Raises KeyError if a document was deleted since the answer was read."""
    documents = {document.id: document for document in await repo.get_documents(saved.document_ids)}
    return [_show(n, sentence, documents) for n, sentence in enumerate(saved.sentences, 1)]


def _show(ordinal: int, sentence: SavedSentence, documents: dict[str, Document]) -> Shown:
    quotes = tuple(
        Quote(documents[q.document_id], q.page, q.start_offset, q.end_offset, q.text)
        if isinstance(q, SavedQuote)
        else LiveQuote(q.title, q.url, q.fetched_at, q.text)
        for q in sentence.quotes
    )
    return Shown(ordinal, sentence.text, quotes)


def _log_step(step: Step, workspace_id: str, request_id: str) -> None:
    fields = {
        "request_id": request_id,
        "workspace_id": workspace_id,
        "step": step.number,
        "tool": step.tool,
        "result": step.outcome,
        "duration_ms": step.duration_ms,
        "result_bytes": step.result_bytes,
    }
    log.info("assistant_step", extra=fields)


async def _until(
    end: float | None, pieces: AsyncIterator[str | Usage]
) -> AsyncIterator[str | Usage]:
    """Raises ModelError at this time."""
    while True:
        try:
            async with asyncio.timeout_at(end):
                piece = await anext(pieces, None)
        except TimeoutError:
            raise ModelError from None
        if piece is None:
            return
        yield piece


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
    citation: Citation, page_starts: dict[str, list[tuple[int, int]]]
) -> SavedQuote | SavedLiveQuote:
    source = citation.source
    if isinstance(source, LiveItem):
        return SavedLiveQuote(source.name, source.url, source.fetched_at, citation.text)
    page = source.page  # where the passage starts; the quote may be on the next one
    for start, number in page_starts.get(source.passage_id, []):
        if start <= citation.start:
            page = number
    return SavedQuote(source.document_id, page, citation.start, citation.end, citation.text)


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
