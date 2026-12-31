"""Asking a question. The answer arrives as events, one checked sentence at a time."""

from collections.abc import AsyncIterable
from contextlib import aclosing
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, RootModel

from casedesk.answer.service import Finished, Quote, Shown, Stage, Status, answer
from casedesk.core.envelope import ErrorBody
from casedesk.core.errors import AppError
from casedesk.http.access import Access, Allow
from casedesk.http.auth import CurrentUser
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.documents import original_page
from casedesk.http.failures import as_app_error
from casedesk.http.request import RequestId
from casedesk.http.search import PassageView, Question, passage_view

ASKS_A_MINUTE = 6  # for each user
VISITOR_ASKS_A_DAY = 20

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/answers", tags=["answers"])


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question


class StageView(BaseModel):
    stage: Literal["searching", "reading", "writing"]


class CitationView(BaseModel):
    document_id: str
    document_name: str
    page: int
    start_offset: int
    end_offset: int
    quote: str
    original_url: str | None


class SentenceView(BaseModel):
    ordinal: int
    text: str
    citations: list[CitationView]


class DoneView(BaseModel):
    status: Status
    closest: list[PassageView]
    degraded: bool


class StatusEvent(BaseModel):
    event: Literal["status"] = "status"
    data: StageView


class SentenceEvent(BaseModel):
    event: Literal["sentence"] = "sentence"
    data: SentenceView


class DoneEvent(BaseModel):
    event: Literal["done"] = "done"
    data: DoneView


class ErrorEvent(BaseModel):
    event: Literal["error"] = "error"
    data: ErrorBody


class AnswerEvent(RootModel[StatusEvent | SentenceEvent | DoneEvent | ErrorEvent]):
    """One event. `event` is its name and `data` is JSON."""


EVENTS: dict[int | str, dict[str, Any]] = {
    200: {
        "model": AnswerEvent,
        "description": "Events: `status` while it works, a `sentence` each time one has passed"
        " the check, then `done` or `error`. After `error`, sentences already sent are still"
        " checked, but the answer is not complete.",
    }
}


async def _may_ask_now(request: Request, user: CurrentUser) -> None:
    wait = request.app.state.asks.take(user.id)
    if not wait and user.is_visitor:
        wait = request.app.state.visitor_asks.take(user.id)
    if wait:
        raise AppError("RATE_LIMITED", retry_after=wait)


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


def _event(what: Stage | Shown | Finished) -> StatusEvent | SentenceEvent | DoneEvent:
    match what:
        case Stage():
            return StatusEvent(data=StageView(stage=what.name))
        case Shown():
            citations = [_citation(quote) for quote in what.quotes]
            view = SentenceView(ordinal=what.ordinal, text=what.text, citations=citations)
            return SentenceEvent(data=view)
        case Finished():
            closest = [passage_view(passage, document) for passage, document in what.closest]
            done = DoneView(status=what.status, closest=closest, degraded=what.degraded)
            return DoneEvent(data=done)


def _send(event: StatusEvent | SentenceEvent | DoneEvent | ErrorEvent) -> ServerSentEvent:
    return ServerSentEvent(event=event.event, data=event.data)


@router.post(
    "",
    summary="Ask a question",
    response_class=EventSourceResponse,
    responses=errors(*IN_WORKSPACE, "PAYLOAD_TOO_LARGE", before_events=True) | EVENTS,
)
async def ask(
    request: Request,
    access: Annotated[Access, Depends(Allow("ask"))],
    _: Annotated[None, Depends(_may_ask_now)],
    request_id: RequestId,
    body: AskRequest,
) -> AsyncIterable[ServerSentEvent]:
    """Every sentence comes with quotes that were found in the documents, word for word.

    A refusal is an ordinary JSON error. Once events have started, a failure is an `error` event.
    If you stop reading, the model stops too.
    """
    state = request.app.state
    events = answer(
        state.pool,
        state.embedder,
        state.chat,
        access.workspace.id,
        body.question,
        request_id=request_id,
    )
    try:
        async with aclosing(events):
            async for what in events:
                yield _send(_event(what))
    except Exception as error:  # noqa: BLE001  (too late for a status, so every crash is an event)
        shown = as_app_error(error)
        request.state.failure = (shown.code, error)  # for the log
        yield _send(ErrorEvent(data=ErrorBody(code=shown.code, message=shown.message)))
