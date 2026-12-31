"""Collects passages in several searches, for questions that one search can't answer."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from typing import Annotated

import psycopg
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from casedesk.core.evidence import Source, label_sources
from casedesk.core.loop import Limits, Step, Tool, ToolFailed, run_loop
from casedesk.db.repo import Document, Match
from casedesk.intake.read import clean
from casedesk.llm.client import ChatModel, ToolCall
from casedesk.llm.prompts import next_step_messages

SECONDS = 45  # for the whole answer. What the steps can't use is kept for writing
LIMITS = Limits()
SEARCH = "search_documents"

type Found = tuple[Match, Document]


def _tidy(text: str) -> str:
    text = " ".join(clean(text).split())
    if not text:
        raise ValueError("must not be blank")
    return text


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    query: Annotated[str, Field(max_length=200), AfterValidator(_tidy)]


TOOL = {
    "type": "function",
    "function": {
        "name": SEARCH,
        "description": "Finds the passages of the documents that fit a few words best.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for, in a few words."}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


class Assistant:
    """One question's searches. Read `steps()` to the end, then `found` holds the passages."""

    def __init__(
        self,
        model: ChatModel,
        question: str,
        look_up: Callable[[str], Awaitable[list[Found]]],
    ) -> None:
        self._model = model
        self._question = question
        self._look_up = look_up
        self._searches: list[tuple[str, list[Found]]] = []
        self.shown_documents: set[str] = set()  # to the model, while it chose

    def steps(self) -> AsyncGenerator[Step]:
        # The question itself first: no model is needed for that, and it is never worse than an
        # ordinary answer. It was checked on arrival, and may be longer than a model's query.
        first = SearchArguments.model_construct(query=self._question)
        tools = {SEARCH: Tool(SearchArguments, self._search)}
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

    async def _search(self, arguments: SearchArguments) -> int:
        try:
            results = await self._look_up(arguments.query)
        except psycopg.OperationalError:
            raise ToolFailed from None
        self._searches.append((arguments.query, results))
        return sum(len(passage.text.encode()) for passage, _ in results)

    async def _choose(self, steps: Sequence[Step]) -> ToolCall | None:
        evidence = as_evidence(self.found)
        self.shown_documents |= {source.document_id for source in evidence.values()}
        searches = [(query, len(results)) for query, results in self._searches]
        messages = next_step_messages(
            self._question, evidence, searches, failed=steps[-1].outcome != "done"
        )
        call, _ = await self._model.choose_tool(messages, [TOOL])
        return call


def as_evidence(found: Sequence[Found]) -> dict[str, Source]:
    return label_sources(
        Source(p.id, document.id, document.name, p.page, p.start_offset, p.text)
        for p, document in found
    )
