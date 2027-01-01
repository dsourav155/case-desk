"""Finding the passages that fit a question best."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from casedesk.core.envelope import Envelope, success
from casedesk.db.repo import Document, Match, for_workspace
from casedesk.db.search import search
from casedesk.http.access import Access, Allow
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.documents import original_page
from casedesk.http.models import models
from casedesk.http.request import RequestId
from casedesk.intake.read import clean

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/search", tags=["search"])


def _tidy(text: str) -> str:
    """Cleaned the same way as the documents, so that the same words match."""
    text = " ".join(clean(text).split())
    if not text:
        raise ValueError("must not be blank")
    return text


type Question = Annotated[str, Field(max_length=1000), AfterValidator(_tidy)]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question
    limit: int = Field(10, ge=1, le=20)


class PageStart(BaseModel):
    number: int
    start_offset: int


class PassageView(BaseModel):
    passage_id: str
    document_id: str
    document_name: str
    page: int
    start_offset: int
    end_offset: int
    text: str
    score: float
    original_url: str | None
    more_pages: list[PageStart] = Field(
        [], description="Where the passage goes on: each further page, and where that page starts."
    )


class SearchResults(BaseModel):
    passages: list[PassageView]
    degraded: bool


def passage_view(
    passage: Match, document: Document, page_starts: list[tuple[int, int]]
) -> PassageView:
    return PassageView(
        passage_id=passage.id,
        document_id=document.id,
        document_name=document.name,
        page=passage.page,
        start_offset=passage.start_offset,
        end_offset=passage.end_offset,
        text=passage.text,
        score=passage.score,
        original_url=original_page(document, passage.page),
        more_pages=[PageStart(number=n, start_offset=start) for start, n in page_starts],
    )


@router.post(
    "", summary="Search the documents", responses=errors(*IN_WORKSPACE, "PAYLOAD_TOO_LARGE")
)
async def passages(
    request: Request,
    access: Annotated[Access, Depends(Allow("search"))],
    request_id: RequestId,
    body: SearchRequest,
) -> Envelope[SearchResults]:
    """The best passages first. Scores only compare passages within one reply.

    degraded: found by words alone, because the model that compares meaning was not available.
    """
    pool = request.app.state.pool
    embedder, _ = models(request, access)
    results = await search(pool, embedder, access.workspace.id, body.question, limit=body.limit)
    async with pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        found = await repo.get_documents(list({p.document_id for p in results.passages}))
        page_starts = await repo.get_page_starts([p.id for p in results.passages])
    documents = {document.id: document for document in found}
    views = [
        passage_view(passage, document, page_starts.get(passage.id, []))
        for passage in results.passages
        # Not there: deleted since the search.
        if (document := documents.get(passage.document_id))
    ]
    return success(SearchResults(passages=views, degraded=results.degraded), request_id)
