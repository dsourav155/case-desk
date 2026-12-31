"""Lets a model choose what to look up next, within limits that it can't change."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from casedesk.llm.client import ModelError, ToolCall

UNKNOWN = "unknown"

log = logging.getLogger(__name__)

type Outcome = Literal["done", "refused", "failed", "unavailable", "timed_out"]


@dataclass(frozen=True, slots=True)
class Limits:
    steps: int = 4
    tool_seconds: float = 10
    seconds: float = 30  # for all steps together, choosing included


@dataclass(frozen=True, slots=True)
class Tool:
    arguments: type[BaseModel]
    run: Callable[[Any], Awaitable[int]]  # keeps what it finds, and gives its size in bytes


@dataclass(frozen=True, slots=True)
class Step:
    number: int
    tool: str  # one of ours or UNKNOWN, never the model's own words
    outcome: Outcome
    duration_ms: int
    result_bytes: int


class ToolRefused(Exception):
    """The tool may not be used like this."""


class ToolFailed(Exception):
    """The tool could not do its work. The loop goes on without it."""


class ToolUnavailable(Exception):
    """Another system, which the tool needs, can't be reached or used."""


async def run_loop(
    first: tuple[str, BaseModel],
    choose: Callable[[Sequence[Step]], Awaitable[ToolCall | None]],
    tools: Mapping[str, Tool],
    limits: Limits,
) -> AsyncGenerator[Step]:
    """Each step once it is over. The first call is ours, all others are the model's choice.

    It ends when the model has enough, fails or asks for the same thing again, and at the limits.
    """
    now = asyncio.get_running_loop().time
    end = now() + limits.seconds
    steps: list[Step] = []
    name = first[0]
    arguments: BaseModel | None = first[1]
    made = {_key(*first)}
    while True:
        start = now()
        outcome: Outcome = "refused"
        size = 0
        if arguments is not None:
            try:
                async with asyncio.timeout_at(min(start + limits.tool_seconds, end)):
                    size = await tools[name].run(arguments)
                outcome = "done"
            except ToolRefused:
                outcome = "refused"
            except ToolFailed:
                outcome = "failed"
            except ToolUnavailable:
                outcome = "unavailable"
            except TimeoutError:
                outcome = "timed_out"
        shown = name if name in tools else UNKNOWN
        steps.append(Step(len(steps) + 1, shown, outcome, round((now() - start) * 1000), size))
        yield steps[-1]
        if len(steps) == limits.steps or now() >= end:
            return
        try:
            async with asyncio.timeout_at(end):
                call = await choose(steps)
        except (ModelError, TimeoutError):  # what was found so far may be enough
            log.warning("no_next_step", exc_info=True)
            return
        if call is None:
            return
        name, arguments = call.name, _read(call, tools)
        key = _key(name, arguments or call.arguments)
        if key in made:
            return
        made.add(key)


def _read(call: ToolCall, tools: Mapping[str, Tool]) -> BaseModel | None:
    """None if there is no such tool, or it doesn't take these arguments."""
    if call.name not in tools:
        return None
    try:
        return tools[call.name].arguments.model_validate_json(call.arguments)
    except ValidationError:
        return None


def _key(name: str, arguments: BaseModel | str) -> tuple[str, str]:
    text = arguments if isinstance(arguments, str) else arguments.model_dump_json()
    return name, text.casefold()
