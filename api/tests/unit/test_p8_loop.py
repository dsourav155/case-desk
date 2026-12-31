"""The loop stops whatever the model does."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence

import pytest
from pydantic import BaseModel, ConfigDict

from casedesk.core.loop import Limits, Step, Tool, ToolFailed, run_loop
from casedesk.llm.client import ModelBusy, ModelError, ToolCall

QUICK = Limits(steps=4, tool_seconds=0.1, seconds=0.35)


class Words(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    query: str


def look(query: str) -> ToolCall:
    return ToolCall("look", f'{{"query": "{query}"}}')


type Turn = ToolCall | ModelError | None


class Bench:
    """A scripted chooser and one tool, both of which note what happened."""

    def __init__(self, *turns: Turn, run: Callable[[str], Awaitable[int]] | None = None) -> None:
        self.turns = iter(turns)
        self.told: list[list[Step]] = []
        self.ran: list[str] = []
        self._run = run

    async def choose(self, steps: Sequence[Step]) -> ToolCall | None:
        self.told.append(list(steps))
        turn = next(self.turns)
        if isinstance(turn, ModelError):
            raise turn
        return turn

    async def look(self, words: Words) -> int:
        self.ran.append(words.query)
        return await self._run(words.query) if self._run else 5

    async def steps(self, limits: Limits = QUICK) -> list[Step]:
        tools = {"look": Tool(Words, self.look)}
        first = ("look", Words(query="first"))
        return [step async for step in run_loop(first, self.choose, tools, limits)]


def outcomes(steps: list[Step]) -> list[str]:
    return [step.outcome for step in steps]


async def test_it_stops_when_the_model_has_enough() -> None:
    bench = Bench(look("second"), None)
    steps = await bench.steps()
    assert [(s.number, s.tool, s.outcome, s.result_bytes) for s in steps] == [
        (1, "look", "done", 5),
        (2, "look", "done", 5),
    ]
    assert bench.ran == ["first", "second"]
    assert bench.told == [steps[:1], steps]


async def test_a_model_that_never_stops_gets_four_steps() -> None:
    bench = Bench(*(look(f"q{n}") for n in range(100)))
    assert len(await bench.steps()) == 4
    assert bench.ran == ["first", "q0", "q1", "q2"]
    assert len(bench.told) == 3  # and isn't asked again when no step is left


@pytest.mark.parametrize("again", ["first", "FIRST"])
async def test_the_same_call_twice_ends_it(again: str) -> None:
    bench = Bench(look("second"), look(again))
    assert len(await bench.steps()) == 2
    assert bench.ran == ["first", "second"]


@pytest.mark.parametrize(
    "call",
    [
        ToolCall("sync_now", "{}"),
        ToolCall("look", "{}"),
        ToolCall("look", "not json"),
        ToolCall("look", '{"query": 5}'),
        ToolCall("look", '{"query": "x", "workspace": "other"}'),
    ],
    ids=["unknown tool", "nothing", "not json", "wrong type", "one too many"],
)
async def test_what_is_not_allowed_is_not_run_but_counts(call: ToolCall) -> None:
    bench = Bench(call, look("second"), look("third"))
    steps = await bench.steps()
    assert outcomes(steps) == ["done", "refused", "done", "done"]
    assert steps[1].result_bytes == 0
    assert bench.ran == ["first", "second", "third"]


async def test_a_made_up_tool_name_goes_no_further() -> None:
    """The model may have copied it from a document, and steps are logged and saved."""
    steps = await Bench(ToolCall("the pilot was drunk", "{}"), None).steps()
    assert steps[1].tool == "unknown"


async def test_the_same_refused_call_twice_ends_it() -> None:
    bad = ToolCall("sync_now", "{}")
    assert outcomes(await Bench(bad, bad).steps()) == ["done", "refused"]


async def test_a_failed_tool_counts_and_the_loop_goes_on() -> None:
    async def run(query: str) -> int:
        if query == "first":
            raise ToolFailed
        return 3

    assert outcomes(await Bench(look("second"), None, run=run).steps()) == ["failed", "done"]


async def test_a_slow_tool_is_stopped() -> None:
    stopped = []

    async def run(query: str) -> int:
        try:
            await asyncio.sleep(30 if query == "first" else 0)
        except asyncio.CancelledError:
            stopped.append(query)
            raise
        return 3

    steps = await Bench(look("second"), None, run=run).steps()
    assert outcomes(steps) == ["timed_out", "done"]
    assert stopped == ["first"]
    assert 90 <= steps[0].duration_ms < 300


async def test_all_steps_together_have_a_time_limit() -> None:
    async def run(_: str) -> int:
        await asyncio.sleep(30)
        return 3

    start = time.perf_counter()
    limits = Limits(steps=100, tool_seconds=0.1, seconds=0.25)
    steps = await Bench(*(look(str(n)) for n in range(9)), run=run).steps(limits)
    assert outcomes(steps) == ["timed_out"] * 3
    assert steps[2].duration_ms < 90  # only what was left
    assert time.perf_counter() - start < 0.5


async def test_a_slow_choice_ends_it() -> None:
    async def choose(_: Sequence[Step]) -> ToolCall | None:
        await asyncio.sleep(30)
        return None

    start = time.perf_counter()
    bench = Bench()
    first = ("look", Words(query="first"))
    steps = [s async for s in run_loop(first, choose, {"look": Tool(Words, bench.look)}, QUICK)]
    assert outcomes(steps) == ["done"]
    assert time.perf_counter() - start < 0.6


@pytest.mark.parametrize("error", [ModelError(), ModelBusy()])
async def test_a_failed_choice_ends_it(error: ModelError) -> None:
    assert outcomes(await Bench(error).steps()) == ["done"]


async def test_a_bug_in_a_tool_is_not_hidden() -> None:
    async def run(_: str) -> int:
        raise KeyError

    with pytest.raises(KeyError):
        await Bench(run=run).steps()


def test_the_real_limits() -> None:
    assert Limits() == Limits(steps=4, tool_seconds=10, seconds=30)
