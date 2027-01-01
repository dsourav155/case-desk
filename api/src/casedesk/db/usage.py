"""The day's allowance. Every model call sets aside what it may cost first, and settles after.

The counts are kept for the whole app and for each workspace. A day ends at 00:00 UTC, as it does
for the provider. When a cost isn't known, all that was set aside counts as used: we may stop
early, but never spend more.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date
from math import ceil
from typing import Literal

import psycopg
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.core.ids import new_id
from casedesk.llm.chat import TOOL_TOKENS
from casedesk.llm.client import (
    TRIES,
    BudgetExceeded,
    ChatModel,
    Embedder,
    Message,
    ModelError,
    ToolCall,
    Usage,
)
from casedesk.llm.pricing import PRICES, list_price_usd, neurons

APP_DAILY = 9000  # neurons, below the 10,000 that are free
# The stand-in costs as much as the model it stands in for, and vectors made on the laptop as much
# as live ones. So the limits work the same everywhere.
CHAT = "@cf/google/gemma-4-26b-a4b-it"
EMBEDDING = "@cf/baai/bge-m3"
DEAREST = max(PRICES, key=lambda name: PRICES[name].neurons_out)
BYTES_A_TOKEN = 2  # about 4 in English. Fewer here, so that the guess is too high, not too low

type Kind = Literal["answer", "choose", "embed"]

log = logging.getLogger(__name__)
_settling: set[asyncio.Task[None]] = set()  # kept here, or they could be thrown away unfinished


# --- The counts ---

_TODAY = "(now() AT TIME ZONE 'utc')::date"
_SECONDS_LEFT = (
    f"SELECT ceil(extract(epoch FROM (({_TODAY} + 1)::timestamp AT TIME ZONE 'utc') - now()))::int"  # noqa: S608
)


async def reserve(
    connection: AsyncConnection, workspace_id: str, amount: int, app_cap: int
) -> date:
    """Counts the amount for the app and the workspace, or raises BudgetExceeded and for neither.

    Whoever comes second waits for the first one's row, so together they can't pass a limit. The
    app's row always comes first, so no two can wait for each other.
    """
    async with connection.transaction():
        found = await connection.execute(
            f"INSERT INTO app.usage_days AS u (scope, day, neurons) SELECT 'app', {_TODAY}, %(n)s"
            " WHERE %(n)s <= %(cap)s"
            " ON CONFLICT (scope, day) DO UPDATE SET neurons = u.neurons + excluded.neurons"
            " WHERE u.neurons + excluded.neurons <= %(cap)s RETURNING day",
            {"n": amount, "cap": app_cap},
        )
        row = await found.fetchone()
        if row:
            found = await connection.execute(
                f"INSERT INTO app.usage_days AS u (scope, day, neurons) SELECT id, {_TODAY}, %(n)s"  # noqa: S608
                " FROM app.workspaces WHERE id = %(id)s AND %(n)s <= daily_neurons"
                " ON CONFLICT (scope, day) DO UPDATE SET neurons = u.neurons + excluded.neurons"
                " WHERE u.neurons + excluded.neurons <="
                " (SELECT daily_neurons FROM app.workspaces WHERE id = %(id)s) RETURNING day",
                {"n": amount, "id": workspace_id},
            )
            row = await found.fetchone()
        if row is None:
            raise BudgetExceeded(await _seconds_left(connection))
        day: date = row[0]
        return day


async def settle(
    connection: AsyncConnection, workspace_id: str, day: date, reserved: int, used: int
) -> None:
    """Corrects both counts, on the day from which the amount was taken."""
    async with connection.transaction():
        for scope in ("app", workspace_id):
            await connection.execute(
                "UPDATE app.usage_days SET neurons = greatest(0, neurons + %s)"
                " WHERE scope = %s AND day = %s",
                (used - reserved, scope, day),
            )


async def check_room(
    connection: AsyncConnection, workspace_id: str, amount: int, app_cap: int
) -> None:
    """Raises BudgetExceeded if that much is not left. Nothing is set aside."""
    found = await connection.execute(
        "SELECT coalesce(a.neurons, 0) + %(n)s <= %(cap)s"  # noqa: S608
        " AND coalesce(u.neurons, 0) + %(n)s <= w.daily_neurons"
        " FROM app.workspaces w"
        f" LEFT JOIN app.usage_days a ON a.scope = 'app' AND a.day = {_TODAY}"
        f" LEFT JOIN app.usage_days u ON u.scope = w.id AND u.day = {_TODAY}"
        " WHERE w.id = %(id)s",
        {"n": amount, "cap": app_cap, "id": workspace_id},
    )
    row = await found.fetchone()
    if row is None or not row[0]:
        raise BudgetExceeded(await _seconds_left(connection))


async def _seconds_left(connection: AsyncConnection) -> int:
    row = await (await connection.execute(_SECONDS_LEFT)).fetchone()
    assert row  # noqa: S101
    return max(1, row[0])


# --- What a call may cost ---


def _price(model: str, kind: Kind) -> str:
    """Whose price counts for this model."""
    if kind == "embed":
        return EMBEDDING
    if model == "fake":
        return CHAT
    return model if model in PRICES else DEAREST


def most(model: str, kind: Kind, size: int, output_tokens: int) -> int:
    """Neurons for one try, given the size of the input in bytes."""
    return ceil(neurons(_price(model, kind), Usage(size // BYTES_A_TOKEN + 1, output_tokens)))


def _size(messages: Sequence[Message]) -> int:
    return sum(len(message.content.encode(errors="replace")) for message in messages)


# --- The calls ---


@dataclass
class _Call:
    usage: Usage | None = None
    has_text: bool = False


@dataclass(frozen=True)
class Meter:
    """Counts for one request. The models it gives are used like any other."""

    pool: AsyncConnectionPool[AsyncConnection]
    app_cap: int
    workspace_id: str
    user_id: str
    request_id: str

    def chat(self, model: ChatModel) -> ChatModel:
        return _MeteredChat(self, model)

    def embedder(self, embedder: Embedder) -> Embedder:
        return _MeteredEmbedder(self, embedder)

    @asynccontextmanager
    async def call(self, kind: Kind, model: str, one_try: int) -> AsyncIterator[_Call]:
        reserved = used = TRIES * one_try
        async with self.pool.connection() as connection:
            day = await reserve(connection, self.workspace_id, reserved, self.app_cap)
        call = _Call()
        started = time.perf_counter()
        price = _price(model, kind)
        try:
            yield call
        except ModelError as error:
            used = error.paid * one_try
            raise
        except BaseException:
            # The reader left. Once there is text, no other try follows.
            used = one_try if call.has_text else reserved
            raise
        finally:
            usage = call.usage or Usage(0)
            if call.usage:
                used = ceil(neurons(price, usage)) + usage.lost * one_try
            event = {
                "id": new_id(),
                "workspace_id": self.workspace_id,
                "user_id": self.user_id,
                "request_id": self.request_id,
                "kind": kind,
                "model": EMBEDDING if kind == "embed" else model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "neurons": used,
                "list_price_usd": list_price_usd(price, usage),
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }
            # By itself, so that it is finished even if whoever asked has been cancelled.
            task = asyncio.create_task(self._settle(day, reserved, event))
            _settling.add(task)
            task.add_done_callback(_settling.discard)
            await asyncio.shield(task)

    async def _settle(self, day: date, reserved: int, event: Mapping[str, object]) -> None:
        used = event["neurons"]
        assert isinstance(used, int)  # noqa: S101
        try:
            async with self.pool.connection() as connection, connection.transaction():
                await settle(connection, self.workspace_id, day, reserved, used)
                if used:
                    await connection.execute(
                        "INSERT INTO app.usage_events (id, workspace_id, user_id, request_id, kind,"
                        " model, input_tokens, output_tokens, neurons, list_price_usd, latency_ms)"
                        " VALUES (%(id)s, %(workspace_id)s, %(user_id)s, %(request_id)s, %(kind)s,"
                        " %(model)s, %(input_tokens)s, %(output_tokens)s, %(neurons)s,"
                        " %(list_price_usd)s, %(latency_ms)s)",
                        event,
                    )
        except psycopg.Error:  # all of it stays counted, and the answer isn't lost
            log.warning("usage_not_settled", exc_info=True, extra={"request_id": self.request_id})


@dataclass(frozen=True)
class _MeteredChat:
    _meter: Meter
    _model: ChatModel

    @property
    def name(self) -> str:
        return self._model.name

    async def stream(
        self, messages: Sequence[Message], max_tokens: int
    ) -> AsyncGenerator[str | Usage]:
        one_try = most(self.name, "answer", _size(messages), max_tokens)
        async with (
            self._meter.call("answer", self.name, one_try) as call,
            aclosing(self._model.stream(messages, max_tokens)) as pieces,
        ):
            async for piece in pieces:
                if isinstance(piece, Usage):
                    call.usage = piece
                else:
                    call.has_text = True
                yield piece

    async def choose_tool(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, object]]
    ) -> tuple[ToolCall | None, Usage | None]:
        size = _size(messages) + len(json.dumps(list(tools)))
        one_try = most(self.name, "choose", size, TOOL_TOKENS)
        async with self._meter.call("choose", self.name, one_try) as call:
            chosen, call.usage = await self._model.choose_tool(messages, tools)
        return chosen, call.usage


def count_for[T](model: T, request_id: str) -> T:
    """The same model, with its calls written down for this request. For commands that ask several
    questions, or their answers could not be told apart."""
    if isinstance(model, _MeteredChat | _MeteredEmbedder):
        return replace(model, _meter=replace(model._meter, request_id=request_id))
    return model


@dataclass(frozen=True)
class _MeteredEmbedder:
    _meter: Meter
    _embedder: Embedder

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        size = sum(len(text.encode(errors="replace")) for text in texts)
        async with self._meter.call("embed", EMBEDDING, most("", "embed", size, 0)) as call:
            vectors, call.usage = await self._embedder.embed(texts)
        return vectors, call.usage
