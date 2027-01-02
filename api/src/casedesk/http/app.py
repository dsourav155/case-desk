"""The web app: one response shape, one log line per request, and health checks."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from weakref import WeakValueDictionary

import httpx2
import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from casedesk import __version__
from casedesk.answer.hub import Hub
from casedesk.config import Settings, load_settings
from casedesk.core.envelope import Envelope, failure, success
from casedesk.core.errors import STATUS, AppError
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.db.retention import keep_clean
from casedesk.http.answers import ADDRESS_ASKS_A_DAY, ASKS_A_MINUTE, VISITOR_ASKS_A_DAY
from casedesk.http.answers import router as answers
from casedesk.http.audit import router as audit
from casedesk.http.auth import TokenChecker
from casedesk.http.describe import errors, operation_id
from casedesk.http.documents import UPLOADS_AT_ONCE
from casedesk.http.documents import router as documents
from casedesk.http.failures import as_app_error
from casedesk.http.limits import RateLimit
from casedesk.http.members import accepting, invites, members
from casedesk.http.request import RequestId
from casedesk.http.search import router as search
from casedesk.http.usage import router as usage
from casedesk.http.workspaces import router as workspaces
from casedesk.intake.extract import Extractor
from casedesk.intake.upload import Uploader
from casedesk.intake.worker import Worker
from casedesk.llm.chat import open_chat
from casedesk.llm.embed import open_embedder

__all__ = ["SCHEMA", "RequestId", "create_app", "description"]

SCHEMA = "0008"  # the newest migration this code needs
READY_SECONDS = 1
MAX_BODY = 64 * 1024
REQUESTS_A_MINUTE = 60  # for each user
SAFETY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Strict-Transport-Security": "max-age=31536000",
    "Cache-Control": "no-store",  # replies hold private text
}
_HEALTH = ("/health", "/awake", "/ready")
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

log = logging.getLogger(__name__)


async def _respond(request: Request, error: Exception) -> JSONResponse:
    shown = as_app_error(error)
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


async def _health(request: Request, response: Response, request_id: RequestId) -> Envelope[Status]:
    """The app is running. X-Version names the commit, if the host told it."""
    if version := request.app.state.version:
        response.headers["X-Version"] = version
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
            open_chat(settings) as chat,
        ):
            app.state.pool = pool
            app.state.requests = RateLimit(REQUESTS_A_MINUTE, 60)
            app.state.asks = RateLimit(ASKS_A_MINUTE, 60)
            app.state.visitor_asks = RateLimit(VISITOR_ASKS_A_DAY, 24 * 3600)
            app.state.address_asks = RateLimit(ADDRESS_ASKS_A_DAY, 24 * 3600)
            app.state.embedder = embedder
            app.state.chat = chat
            app.state.app_cap = settings.app_daily_neurons
            app.state.answering = WeakValueDictionary()  # a lock for each user who is asking
            app.state.hub = None
            if settings.hub_url and settings.hub_key:
                app.state.hub = Hub(settings.hub_url, settings.hub_key.get_secret_value())
            app.state.tokens = TokenChecker(client, settings.jwks_url, settings.web_origin)
            app.state.uploader = Uploader(
                pool,
                Extractor(max_pages=settings.max_pages),
                max_bytes=settings.max_file_mb * 2**20,
            )
            app.state.upload_slots = asyncio.Semaphore(UPLOADS_AT_ONCE)
            app.state.worker = worker = Worker(pool, embedder, app_cap=settings.app_daily_neurons)
            tasks = [asyncio.create_task(worker.run()), asyncio.create_task(keep_clean(pool))]
            try:
                yield
            finally:
                # A document cut off here is taken up again once its lease runs out.
                for task in tasks:
                    task.cancel()
                await asyncio.wait(tasks)

    app = FastAPI(
        title="case-desk",
        version=__version__,
        description="Ask questions about a workspace's documents, or search them. Every JSON reply"
        " has the same shape, and every `/v1` route needs a token from the web app.",
        generate_unique_id_function=operation_id,
        lifespan=lifespan,
        openapi_url=None,
        redirect_slashes=False,
    )  # without openapi_url there are no /docs pages either
    app.state.version = (settings.commit or "")[:7]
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
    # For the web app. Ad blockers refuse /health, because a common list has "||onrender.com/health".
    app.add_api_route(
        "/awake",
        _health,
        name="awake",
        tags=["health"],
        summary="Is the app running? For browsers",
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
    app.include_router(answers)
    app.include_router(members)
    app.include_router(invites)
    app.include_router(accepting)
    app.include_router(audit)
    app.include_router(usage)
    return app


def description() -> str:
    """The API description, as saved in openapi.json. Describing needs no database."""
    app = create_app(load_settings({"DATABASE_URL": "postgresql://not-used"}))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
