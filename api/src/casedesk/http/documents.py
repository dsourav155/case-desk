"""Uploading documents and reading them back."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError

from casedesk.core.envelope import Envelope, success
from casedesk.core.errors import AppError, Detail
from casedesk.core.ids import is_id
from casedesk.db.audit import add_audit
from casedesk.db.repo import Document, Repo, for_workspace
from casedesk.http.access import Access, Allow
from casedesk.http.cursors import make_cursor, read_cursor
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.request import RequestId
from casedesk.intake.upload import FileInfo

UPLOADS_AT_ONCE = 2  # each holds a whole file in memory
UPLOAD_SECONDS = 120

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/documents", tags=["documents"])

type Reader = Annotated[Access, Depends(Allow("view"))]


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    source_url: str | None
    mime: str
    page_count: int
    char_count: int
    status: Literal["processing", "ready", "failed"]
    error_code: str | None
    created_at: datetime


class DocumentList(BaseModel):
    items: list[DocumentView]
    next_cursor: str | None


class PageView(BaseModel):
    document_id: str
    document_name: str
    page_count: int
    number: int
    start_offset: int
    text: str
    original_url: str | None


def original_page(document: Document, number: int) -> str | None:
    """A link to this page where the original is published. Only PDFs have pages to link to."""
    if document.source_url and document.mime == "application/pdf":
        return f"{document.source_url}#page={number}"
    return document.source_url


def _wrong(field: str, message: str) -> AppError:
    return AppError("VALIDATION_ERROR", details=[Detail(field=field, message=message)])


async def in_time(chunks: AsyncIterator[bytes], seconds: float) -> AsyncIterator[bytes]:
    """The same chunks, but the whole must arrive in time."""
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        try:
            async with asyncio.timeout_at(deadline):
                chunk = await anext(chunks, None)
        except TimeoutError:
            raise AppError("VALIDATION_ERROR", "The upload took too long.") from None
        if chunk is None:
            return
        yield chunk


def _file_info(name: str, source_url: str | None) -> FileInfo:
    try:
        decoded = unquote(name, errors="strict")
    except UnicodeDecodeError:
        raise _wrong("header.x-file-name", "must be percent-encoded UTF-8") from None
    try:
        return FileInfo(name=decoded, source_url=source_url)
    except ValidationError:
        raise _wrong(
            "header.x-source-url", "must be a full https address without a user name or password"
        ) from None


@router.post(
    "",
    status_code=202,
    summary="Upload a document",
    response_description="Saved, and being made searchable",
    responses={
        200: {"model": Envelope[DocumentView], "description": "This workspace has the file already"}
    }
    | errors(
        *IN_WORKSPACE,
        "FORBIDDEN",
        "PAYLOAD_TOO_LARGE",
        "UNSUPPORTED_FILE",
        "ENCRYPTED_FILE",
        "DAMAGED_FILE",
        "NO_TEXT",
        "TOO_MANY_PAGES",
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload(
    request: Request,
    response: Response,
    access: Annotated[Access, Depends(Allow("upload"))],
    request_id: RequestId,
    x_file_name: Annotated[str, Header(max_length=2000)],
    x_source_url: Annotated[str | None, Header()] = None,
) -> Envelope[DocumentView]:
    """Send the file itself as the body, and its name, percent-encoded, in X-File-Name."""
    # Not a form: forms put larger files on disk. Not in the address: names are private.
    info = _file_info(x_file_name, x_source_url)
    request.state.large_body = True  # the uploader stops at its own limit
    slots: asyncio.Semaphore = request.app.state.upload_slots
    if slots.locked():
        raise AppError(
            "UNAVAILABLE", "Other files are being read right now. Try again.", retry_after=10
        )
    async with slots:
        document, is_new = await request.app.state.uploader.add(
            access.workspace.id,
            access.user.id,
            info,
            in_time(request.stream(), UPLOAD_SECONDS),
            request_id=request_id,
        )
    if is_new:
        request.app.state.worker.wake()
    else:
        response.status_code = 200
    return success(DocumentView.model_validate(document), request_id)


@router.get("", summary="List documents", responses=errors(*IN_WORKSPACE))
async def list_all(
    request: Request,
    access: Reader,
    request_id: RequestId,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> Envelope[DocumentList]:
    """Newest first. Pass next_cursor as cursor to get the next part."""
    before = read_cursor(cursor) if cursor is not None else None
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        found = await repo.list_documents(before=before, limit=limit + 1)
    more, found = len(found) > limit, found[:limit]
    next_cursor = make_cursor(found[-1].created_at, found[-1].id) if more else None
    items = [DocumentView.model_validate(document) for document in found]
    return success(DocumentList(items=items, next_cursor=next_cursor), request_id)


async def _find(repo: Repo, document_id: str) -> Document:
    document = await repo.get_document(document_id) if is_id(document_id) else None
    if document is None:
        raise AppError("NOT_FOUND")
    return document


@router.get("/{document_id}", summary="Get a document", responses=errors(*IN_WORKSPACE))
async def get_one(
    request: Request, access: Reader, request_id: RequestId, document_id: str
) -> Envelope[DocumentView]:
    """One document. Its status is processing, ready or failed."""
    async with request.app.state.pool.connection() as connection:
        document = await _find(for_workspace(connection, access.workspace.id), document_id)
    return success(DocumentView.model_validate(document), request_id)


@router.delete(
    "/{document_id}", summary="Delete a document", responses=errors(*IN_WORKSPACE, "FORBIDDEN")
)
async def delete(
    request: Request,
    access: Annotated[Access, Depends(Allow("delete"))],
    request_id: RequestId,
    document_id: str,
) -> Envelope[DocumentView]:
    """With its text, its search data and every saved answer that was given it. No way back."""
    if not is_id(document_id):
        raise AppError("NOT_FOUND")
    workspace_id = access.workspace.id
    async with request.app.state.pool.connection() as connection, connection.transaction():
        document = await for_workspace(connection, workspace_id).delete_document(document_id)
        if document is None:
            raise AppError("NOT_FOUND")
        await add_audit(
            connection, workspace_id, access.user.id, "delete", document_id, "done", request_id
        )
    return success(DocumentView.model_validate(document), request_id)


@router.get("/{document_id}/pages/{number}", summary="Get a page", responses=errors(*IN_WORKSPACE))
async def get_page(
    request: Request, access: Reader, request_id: RequestId, document_id: str, number: int
) -> Envelope[PageView]:
    """The text of one page, and a link to that page of the original if it is published."""
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        document = await _find(repo, document_id)
        page = await repo.get_page(document_id, number)
    if page is None:
        raise AppError("NOT_FOUND")
    view = PageView(
        document_id=document.id,
        document_name=document.name,
        page_count=document.page_count,
        number=page.number,
        start_offset=page.start_offset,
        text=page.text,
        original_url=original_page(document, number),
    )
    return success(view, request_id)
