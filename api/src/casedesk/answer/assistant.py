"""Collects passages in several searches, for questions that one search can't answer."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from itertools import zip_longest

import psycopg

from casedesk.answer.hub import LiveItems
from casedesk.core.evidence import Evidence, Source, label_sources
from casedesk.core.loop import Limits, Step, ToolFailed, run_loop
from casedesk.core.policy import SEARCH, Policy, Run, Words
from casedesk.db.repo import Document, Match
from casedesk.llm.client import ChatModel, ToolCall
from casedesk.llm.prompts import next_live_step_messages, next_step_messages

SECONDS = 45  # for the whole answer. What the steps can't use is kept for writing
LIMITS = Limits()

type Found = tuple[Match, Document]


class Assistant:
    """One question's searches. Read `steps()` to the end, then `evidence` is what they found."""

    def __init__(
        self,
        model: ChatModel,
        question: str,
        look_up: Callable[[str], Awaitable[list[Found]]],
        policy: Policy,
        hub: Mapping[str, Run] | None = None,
        live: LiveItems | None = None,
    ) -> None:
        self._model = model
        self._question = question
        self._look_up = look_up
        self._policy = policy
        self._live = live
        self._hub = hub or (live.runs if live else {})
        self._searches: list[tuple[str, list[Found]]] = []
        self.shown_documents: set[str] = set()  # to the model, while it chose

    def steps(self) -> AsyncGenerator[Step]:
        # The question itself first: no model is needed for that, and it is never worse than an
        # ordinary answer. It was checked on arrival, and may be longer than a model's query.
        first = Words.model_construct(query=self._question)
        tools = self._policy.tools({**self._hub, SEARCH: self._search})
        return run_loop((SEARCH, first), self._choose, tools, LIMITS)

    @property
    def found(self) -> list[Found]:
        """The best of each search first, and among equals the newest, each passage once."""
        ranked = [
            (rank, -number, found)
            for number, (_, results) in enumerate(self._searches)
            for rank, found in enumerate(results)
        ]
        best: dict[str, Found] = {}
        for *_, found in sorted(ranked, key=lambda each: each[:2]):
            best.setdefault(found[0].id, found)
        return list(best.values())

    @property
    def evidence(self) -> dict[str, Evidence]:
        """Live items and passages in turn, so that neither leaves no room for the other."""
        live = self._live.best if self._live else []
        pairs = zip_longest(live, _sources(self.found))
        return label_sources(source for pair in pairs for source in pair if source)

    async def _search(self, arguments: Words) -> int:
        try:
            results = await self._look_up(arguments.query)
        except psycopg.OperationalError:
            raise ToolFailed from None
        self._searches.append((arguments.query, results))
        return sum(len(passage.text.encode()) for passage, _ in results)

    async def _choose(self, steps: Sequence[Step]) -> ToolCall | None:
        searches = [(query, len(results)) for query, results in self._searches]
        failed = steps[-1].outcome != "done"
        is_first = len(steps) == 1
        if self._policy.shows_documents:
            passages = as_evidence(self.found)
            self.shown_documents |= {source.document_id for source in passages.values()}
            messages = next_step_messages(self._question, passages, searches, failed=failed)
        else:
            live = self._live
            messages = next_live_step_messages(
                self._question,
                searches,
                live.searches if live else [],
                live.best if live else [],
                [(change.id, change.title) for change in live.changes] if live else [],
                failed=failed,
                is_first=is_first,
                is_down=live is not None and live.is_down,
            )
        tools = self._policy.offered_first if is_first else self._policy.offered
        call, _ = await self._model.choose_tool(messages, tools)
        return call


def as_evidence(found: Sequence[Found]) -> dict[str, Source]:
    return label_sources(_sources(found))


def _sources(found: Sequence[Found]) -> list[Source]:
    return [
        Source(p.id, document.id, document.name, p.page, p.start_offset, p.text)
        for p, document in found
    ]
