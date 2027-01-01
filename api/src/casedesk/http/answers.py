"""Asking a question, and reading one's own answers again.

A new answer arrives as events, one checked sentence at a time.
"""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, MutableMapping
from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, RootModel

from casedesk.answer.service import (
    Asker,
    Finished,
    LiveQuote,
    Quote,
    Shown,
    Stage,
    Status,
    answer,
    is_ready,
    most_for_answer,
    show_saved,
)
from casedesk.core.envelope import Envelope, ErrorBody, success
from casedesk.core.errors import AppError
from casedesk.core.ids import is_id
from casedesk.core.loop import Outcome, Step
from casedesk.core.policy import Mode
from casedesk.db.repo import for_workspace
from casedesk.db.usage import check_room
from casedesk.http.access import Access, Allow
from casedesk.http.cursors import make_cursor, read_cursor
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.documents import original_page
from casedesk.http.failures import as_app_error
from casedesk.http.models import models
from casedesk.http.request import RequestId, address_of
from casedesk.http.search import PassageView, Question, passage_view

ASKS_A_MINUTE = 6  # for each user
VISITOR_ASKS_A_DAY = 20
ADDRESS_ASKS_A_DAY = 40  # by all visitors from one internet address, as a new visitor is free
VISITOR_KEEPS = timedelta(hours=24)
WAIT_FOR_THE_LAST = 3  # seconds

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/answers", tags=["answers"])

type Reader = Annotated[Access, Depends(Allow("own_answers"))]


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question
    mode: Mode = Field(
        "documents",
        description="`documents` searches once. `assistant` may take up to four steps: search"
        " again or, if the workspace allows it, look at live items.",
    )


class StageView(BaseModel):
    stage: Literal["searching", "reading", "writing"]


class StepView(BaseModel):
    """What the assistant did, once it is over. Never what it searched for."""

    model_config = ConfigDict(from_attributes=True)

    number: int
    tool: str
    outcome: Outcome
    duration_ms: int


class CitationView(BaseModel):
    document_id: str
    document_name: str
    page: int
    start_offset: int
    end_offset: int
    quote: str
    original_url: str | None


class LiveCitationView(BaseModel):
    """A quote from an item that the integration hub gave, as it was at that time."""

    title: str
    url: str
    fetched_at: datetime
    quote: str


class SentenceView(BaseModel):
    """At least one quote, from the documents or from live items."""

    ordinal: int
    text: str
    citations: list[CitationView]
    live_citations: list[LiveCitationView]


class DoneView(BaseModel):
    answer_id: str | None = Field(
        description="To read it again. None if it was not saved: a document that the model was"
        " given was deleted meanwhile, or the database was not available."
    )
    status: Status
    closest: list[PassageView]
    degraded: bool
    cached: bool = Field(description="A copy of an earlier answer to the same question.")


class StatusEvent(BaseModel):
    event: Literal["status"] = "status"
    data: StageView


class StepEvent(BaseModel):
    event: Literal["step"] = "step"
    data: StepView


class SentenceEvent(BaseModel):
    event: Literal["sentence"] = "sentence"
    data: SentenceView


class DoneEvent(BaseModel):
    event: Literal["done"] = "done"
    data: DoneView


class ErrorEvent(BaseModel):
    event: Literal["error"] = "error"
    data: ErrorBody


class AnswerSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    question: str
    status: Status
    created_at: datetime


class AnswerView(AnswerSummary):
    sentences: list[SentenceView]


class AnswerList(BaseModel):
    items: list[AnswerSummary]
    next_cursor: str | None


class AnswerEvent(RootModel[StatusEvent | StepEvent | SentenceEvent | DoneEvent | ErrorEvent]):
    """One event. `event` is its name and `data` is JSON."""


EVENTS: dict[int | str, dict[str, Any]] = {
    200: {
        "model": AnswerEvent,
        "description": "Events: `status` while it works, a `step` after each step of the assistant, a `sentence` each time one has passed"
        " the check, then `done` or `error`. After `error`, sentences already sent are still"
        " checked, but the answer is not complete.",
    }
}


type Asking = Annotated[Access, Depends(Allow("ask"))]


async def _may_ask_now(request: Request, access: Asking, body: AskRequest) -> AsyncIterator[None]:
    """The limits protect the model, so questions that don't reach it aren't counted."""
    state, user, workspace = request.app.state, access.user, access.workspace
    _, chat = models(request, access)
    if body.mode == "documents":
        async with state.pool.connection() as connection:
            if await is_ready(connection, workspace.id, body.question, chat.name):
                yield
                return
    async with _one_at_a_time(state.answering, user.id):
        # Here, so that it is an ordinary refusal. The model's own calls are still checked one by
        # one, because others may ask at the same time.
        async with state.pool.connection() as connection:
            await check_room(connection, workspace.id, most_for_answer(chat.name), state.app_cap)
        wait = state.asks.take(user.id)
        if not wait and user.is_visitor:
            wait = state.visitor_asks.take(user.id) or state.address_asks.take(address_of(request))
        if wait:
            raise AppError("RATE_LIMITED", retry_after=wait)
        yield


@asynccontextmanager
async def _one_at_a_time(
    locks: MutableMapping[str, asyncio.Lock], user_id: str
) -> AsyncIterator[None]:
    """Until the answer has been sent. Who leaves one for another question may have to wait briefly,
    because it takes a moment to notice that they left."""
    lock = locks.setdefault(user_id, asyncio.Lock())
    try:
        async with asyncio.timeout(WAIT_FOR_THE_LAST):
            await lock.acquire()
    except TimeoutError:
        message = "Your last question is still being answered. Try again when it is done."
        raise AppError("RATE_LIMITED", message, retry_after=10) from None
    try:
        yield
    finally:
        lock.release()


def _citation(quote: Quote) -> CitationView:
    return CitationView(
        document_id=quote.document.id,
        document_name=quote.document.name,
        page=quote.page,
        start_offset=quote.start,
        end_offset=quote.end,
        quote=quote.text,
        original_url=original_page(quote.document, quote.page),
    )


def _sentence(shown: Shown) -> SentenceView:
    return SentenceView(
        ordinal=shown.ordinal,
        text=shown.text,
        citations=[_citation(quote) for quote in shown.quotes if isinstance(quote, Quote)],
        live_citations=[
            LiveCitationView(
                title=quote.title, url=quote.url, fetched_at=quote.fetched_at, quote=quote.text
            )
            for quote in shown.quotes
            if isinstance(quote, LiveQuote)
        ],
    )


def _event(
    what: Stage | Step | Shown | Finished,
) -> StatusEvent | StepEvent | SentenceEvent | DoneEvent:
    match what:
        case Stage():
            return StatusEvent(data=StageView(stage=what.name))
        case Step():
            return StepEvent(data=StepView.model_validate(what))
        case Shown():
            return SentenceEvent(data=_sentence(what))
        case Finished():
            closest = [passage_view(*each) for each in what.closest]
            done = DoneView(
                answer_id=what.answer_id,
                status=what.status,
                closest=closest,
                degraded=what.degraded,
                cached=what.cached,
            )
            return DoneEvent(data=done)


def _send(
    event: StatusEvent | StepEvent | SentenceEvent | DoneEvent | ErrorEvent,
) -> ServerSentEvent:
    return ServerSentEvent(event=event.event, data=event.data)


@router.post(
    "",
    summary="Ask a question",
    response_class=EventSourceResponse,
    responses=errors(*IN_WORKSPACE, "PAYLOAD_TOO_LARGE", "BUDGET_EXCEEDED", before_events=True)
    | EVENTS,
)
async def ask(
    request: Request,
    access: Asking,
    _: Annotated[None, Depends(_may_ask_now)],
    request_id: RequestId,
    body: AskRequest,
) -> AsyncIterable[ServerSentEvent]:
    """Every sentence comes with quotes that were found in the sources, word for word.

    A refusal is an ordinary JSON error. Once events have started, a failure is an `error` event.
    If you stop reading, the model stops too, and nothing is saved.
    """
    state = request.app.state
    embedder, chat = models(request, access)
    days = timedelta(days=access.workspace.answer_retention_days)
    asker = Asker(access.user.id, VISITOR_KEEPS if access.user.is_visitor else days)
    events = answer(
        state.pool,
        embedder,
        chat,
        access.workspace.id,
        asker,
        body.question,
        request_id=request_id,
        mode=body.mode,
        hub=state.hub if access.workspace.hub_enabled else None,
    )
    try:
        async with aclosing(events):
            async for what in events:
                yield _send(_event(what))
    except Exception as error:  # noqa: BLE001  (too late for a status, so every crash is an event)
        shown = as_app_error(error)
        request.state.failure = (shown.code, error)  # for the log
        yield _send(ErrorEvent(data=ErrorBody(code=shown.code, message=shown.message)))


@router.get("", summary="List your answers", responses=errors(*IN_WORKSPACE))
async def list_mine(
    request: Request,
    access: Reader,
    request_id: RequestId,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> Envelope[AnswerList]:
    """Only your own, newest first. Pass next_cursor as cursor to get the next part."""
    before = read_cursor(cursor) if cursor is not None else None
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        found = await repo.list_answers(access.user.id, before=before, limit=limit + 1)
    more, found = len(found) > limit, found[:limit]
    next_cursor = make_cursor(found[-1].created_at, found[-1].id) if more else None
    items = [AnswerSummary.model_validate(saved) for saved in found]
    return success(AnswerList(items=items, next_cursor=next_cursor), request_id)


@router.get("/{answer_id}", summary="Get one of your answers", responses=errors(*IN_WORKSPACE))
async def get_one(
    request: Request, access: Reader, request_id: RequestId, answer_id: str
) -> Envelope[AnswerView]:
    """Someone else's answer is not found, even for the owner of the workspace."""
    if not is_id(answer_id):
        raise AppError("NOT_FOUND")
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        saved = await repo.get_answer(access.user.id, answer_id)
        if saved is None:
            raise AppError("NOT_FOUND")
        try:
            shown = await show_saved(repo, saved)
        except KeyError:  # deleted this very moment, together with its document
            raise AppError("NOT_FOUND") from None
    view = AnswerView(
        id=saved.id,
        question=saved.question,
        status=saved.status,  # type: ignore[arg-type]  # pydantic checks it
        created_at=saved.created_at,
        sentences=[_sentence(sentence) for sentence in shown],
    )
    return success(view, request_id)
