"""The web app: one response shape, one log line per request, and health checks."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import httpx2
import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from casedesk.config import Settings, load_settings
from casedesk.core.envelope import Envelope, failure, success
from casedesk.core.errors import STATUS, AppError, Detail
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.http.auth import TokenChecker
from casedesk.http.describe import errors, operation_id
from casedesk.http.documents import UPLOADS_AT_ONCE
from casedesk.http.documents import router as documents
from casedesk.http.limits import RateLimit
from casedesk.http.request import RequestId
from casedesk.http.search import router as search
from casedesk.http.workspaces import router as workspaces
from casedesk.intake.extract import Extractor, FileRefused
from casedesk.intake.upload import Uploader
from casedesk.intake.worker import Worker
from casedesk.llm.client import ModelBusy, ModelError
from casedesk.llm.embed import open_embedder

__all__ = ["SCHEMA", "RequestId", "create_app", "description"]

SCHEMA = "0004"  # the newest migration this code needs
READY_SECONDS = 1
MAX_DETAILS = 10
MAX_BODY = 64 * 1024
REQUESTS_A_MINUTE = 60  # for each user
SAFETY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Strict-Transport-Security": "max-age=31536000",
    "Cache-Control": "no-store",  # replies hold private text
}
_HEALTH = ("/health", "/ready")
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

log = logging.getLogger(__name__)


def _details(error: RequestValidationError) -> list[Detail]:
    """Where the mistakes are. The values sent are left out."""
    return [
        Detail(field=".".join(map(str, mistake["loc"]))[:100], message=mistake["msg"])
        for mistake in error.errors()[:MAX_DETAILS]
    ]


def _as_app_error(error: Exception) -> AppError:
    match error:
        case AppError():
            return error
        case FileRefused():
            return AppError(error.code)
        case ModelBusy():
            return AppError("MODEL_BUSY")
        case ModelError():
            return AppError("MODEL_ERROR")
        case psycopg.OperationalError():  # includes waiting too long for a connection
            return AppError("UNAVAILABLE")
        case RequestValidationError():
            return AppError("VALIDATION_ERROR", details=_details(error))
        case ClientDisconnect():  # nobody is left to read this, but it isn't our failure
            return AppError("VALIDATION_ERROR")
        case HTTPException(status_code=413):
            return AppError("PAYLOAD_TOO_LARGE")
        case HTTPException(status_code=404 | 405):
            return AppError("NOT_FOUND")
        case HTTPException() if error.status_code < 500:
            return AppError("VALIDATION_ERROR")
    return AppError("INTERNAL_ERROR")


async def _respond(request: Request, error: Exception) -> JSONResponse:
    shown = _as_app_error(error)
    request.state.failure = (shown.code, error)
    headers = {}
    if shown.retry_after is not None:
        headers["Retry-After"] = str(shown.retry_after)
    if shown.code == "UNAUTHENTICATED":
        headers["WWW-Authenticate"] = "Bearer"
    body = failure(shown, request.state.request_id).model_dump()
    return JSONResponse(body, STATUS[shown.code], headers)


class RequestLog:
    """Gives each request an id, turns errors into responses, and writes the log line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        request = Request(scope)
        request.state.request_id = id = new_id()
        status: int | None = None
        size = 0

        async def receive_up_to_the_limit() -> Message:
            """Counts what really arrives. The length that the sender declares may be wrong."""
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY and not getattr(request.state, "large_body", False):
                raise HTTPException(413)
            return message

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message).update({"X-Request-Id": id, **SAFETY_HEADERS})
            await send(message)

        try:
            await self.app(scope, receive_up_to_the_limit, send_with_id)
        except Exception as error:  # noqa: BLE001  (every crash must end in the same envelope)
            response = await _respond(request, error)
            if status is None:  # otherwise it is too late, and the server cuts the response off
                await response(scope, receive, send_with_id)
        self._write(request, status, round((time.perf_counter() - started) * 1000))

    @staticmethod
    def _write(request: Request, status: int | None, duration_ms: int) -> None:
        # The pattern, such as /v1/workspaces/{w}. The address itself may hold private text.
        route = getattr(request.scope.get("route"), "path", "none")
        code, error = getattr(request.state, "failure", (None, None))
        if route in _HEALTH and code is None:
            return
        level = logging.INFO
        if code is not None and STATUS[code] >= 500:
            level = logging.ERROR if code == "INTERNAL_ERROR" else logging.WARNING
        fields = {
            "request_id": request.state.request_id,
            "method": request.method if request.method in _METHODS else "OTHER",
            "route": route,
            "status": status,
            "code": code,
            "user_id": getattr(request.state, "user_id", None),
            "workspace_id": getattr(request.state, "workspace_id", None),
            "duration_ms": duration_ms,
        }
        log.log(level, "request", extra=fields, exc_info=error if level > logging.INFO else None)


class Status(BaseModel):
    status: Literal["ok"] = "ok"


async def _health(request_id: RequestId) -> Envelope[Status]:
    """The app is running."""
    return success(Status(), request_id)


async def _ready(request: Request, request_id: RequestId) -> Envelope[Status]:
    """The database answers and has every table this version needs."""
    try:
        async with asyncio.timeout(READY_SECONDS), request.app.state.pool.connection() as db:
            found = await (await db.execute("SELECT version_num FROM alembic_version")).fetchone()
    except (psycopg.Error, TimeoutError) as error:
        raise AppError("UNAVAILABLE") from error
    # A newer database is fine: during a release it is updated before the app is.
    if found is None or found[0] < SCHEMA:
        raise AppError("UNAVAILABLE")
    return success(Status(), request_id)


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with (
            open_pool(settings.database_url.get_secret_value()) as pool,
            httpx2.AsyncClient(timeout=5) as client,
            open_embedder(settings) as embedder,
        ):
            app.state.pool = pool
            app.state.requests = RateLimit(REQUESTS_A_MINUTE, 60)
            app.state.embedder = embedder
            app.state.tokens = TokenChecker(client, settings.jwks_url, settings.web_origin)
            app.state.uploader = Uploader(
                pool,
                Extractor(max_pages=settings.max_pages),
                max_bytes=settings.max_file_mb * 2**20,
            )
            app.state.upload_slots = asyncio.Semaphore(UPLOADS_AT_ONCE)
            app.state.worker = worker = Worker(pool, embedder)
            working = asyncio.create_task(worker.run())
            try:
                yield
            finally:
                # A document cut off here is taken up again once its lease runs out.
                working.cancel()
                await asyncio.wait([working])

    app = FastAPI(
        title="case-desk",
        description="Search a workspace's documents. Every reply has the same shape, and every"
        " `/v1` route needs a token from the web app.",
        generate_unique_id_function=operation_id,
        lifespan=lifespan,
        openapi_url=None,
        redirect_slashes=False,
    )  # without openapi_url there are no /docs pages either
    app.add_middleware(RequestLog)
    # Added last, so it is outermost: the web app can then read every reply, even after a crash.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-File-Name", "X-Source-Url"],
        expose_headers=["X-Request-Id", "Retry-After"],
    )
    # FastAPI answers these two itself unless told otherwise. RequestLog handles all the rest.
    app.add_exception_handler(RequestValidationError, _respond)
    app.add_exception_handler(HTTPException, _respond)
    app.add_api_route(
        "/health",
        _health,
        name="live",
        tags=["health"],
        summary="Is the app running?",
        responses=errors(),
    )
    app.add_api_route(
        "/ready",
        _ready,
        name="ready",
        tags=["health"],
        summary="Can the app do its work?",
        responses=errors("UNAVAILABLE"),
    )
    app.include_router(workspaces)
    app.include_router(documents)
    app.include_router(search)
    return app


def description() -> str:
    """The API description, as saved in openapi.json. Describing needs no database."""
    app = create_app(load_settings({"DATABASE_URL": "postgresql://not-used"}))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
