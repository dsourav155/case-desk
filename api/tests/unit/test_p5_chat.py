import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest

from casedesk.config import load_settings
from casedesk.llm.chat import OpenAIChat, open_chat
from casedesk.llm.client import Message, ModelBusy, ModelCutOff, ModelError, ToolCall, Usage
from casedesk.llm.fake import FakeModel

PRIVATE = "private words"
ASK = [Message("system", "Be brief."), Message("user", PRIVATE)]
GEMMA = "@cf/google/gemma-4-26b-a4b-it"
OSS = "@cf/openai/gpt-oss-120b"
TOOL = {"type": "function", "function": {"name": "search", "parameters": {"type": "object"}}}


def piece(text: str | None = None, finish: str | None = None, **more: Any) -> str:
    delta = {} if text is None else {"content": text}
    return json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **more})


def count(tokens_in: int, tokens_out: int, neurons: float) -> dict[str, Any]:
    return {
        "usage": {
            "prompt_tokens": tokens_in,
            "completion_tokens": tokens_out,
            "neurons": neurons,
        }
    }


# As Cloudflare really sends it: a count with every piece, a zero, and then the total.
GOOD = [
    piece("", **count(21, 0, 0.19)),
    piece("Red", **count(0, 1, 0.03)),
    piece("\nBlue", "stop", **count(0, 4, 0.1)),
    piece(finish="stop", **count(0, 0, 0)),
    piece(finish="stop", **count(21, 6, 0.35)),
    "[DONE]",
]


@dataclass
class Turn:
    events: list[str] = field(default_factory=list)
    status: int = 200
    body: str = ""  # sent instead of events
    wait: float = 0  # before the headers
    pause: float = 0  # before each event
    hang: bool = False  # stay open and silent after the last event
    drop: bool = False  # break the connection without a proper end


class Provider:
    """A real local web server that plays one turn for each request."""

    def __init__(self) -> None:
        self.turns: list[Turn] = []
        self.bodies: list[Any] = []
        self.keys: list[str] = []
        self.asked = asyncio.Event()
        self.gone = asyncio.Event()  # the caller closed the connection while we were busy
        self.url = ""

    async def answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower().split("\r\n")
        headers = dict(line.split(": ", 1) for line in head[1:] if line)
        self.bodies.append(json.loads(await reader.readexactly(int(headers["content-length"]))))
        self.keys.append(headers["authorization"])
        self.asked.set()
        turn = self.turns.pop(0)
        playing = asyncio.create_task(self._play(turn, writer))
        listening = asyncio.create_task(reader.read())  # ends when the caller hangs up
        await asyncio.wait([playing, listening], return_when=asyncio.FIRST_COMPLETED)
        if not playing.done():
            self.gone.set()
        for task in (playing, listening):
            task.cancel()
        await asyncio.gather(playing, listening, return_exceptions=True)
        writer.close()

    async def _play(self, turn: Turn, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(turn.wait)
        kind = "application/json" if turn.body else "text/event-stream"
        writer.write(
            f"HTTP/1.1 {turn.status} X\r\ncontent-type: {kind}\r\nconnection: close\r\n"
            "transfer-encoding: chunked\r\n\r\n".encode()
        )
        for text in [turn.body] if turn.body else [f"data: {event}\n\n" for event in turn.events]:
            await asyncio.sleep(turn.pause)
            writer.write(f"{len(text.encode()):x}\r\n{text}\r\n".encode())
            await writer.drain()
        if turn.hang:
            await asyncio.sleep(30)
        if not turn.drop:
            writer.write(b"0\r\n\r\n")
        await writer.drain()


@pytest.fixture
async def provider() -> AsyncIterator[Provider]:
    provider = Provider()
    async with await asyncio.start_server(provider.answer, "127.0.0.1", 0) as server:
        provider.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        yield provider


@asynccontextmanager
async def chat(
    provider: Provider, model: str = GEMMA, first: float = 5, whole: float = 10
) -> AsyncIterator[OpenAIChat]:
    async with OpenAIChat(
        provider.url, "the-key", model, first_seconds=first, seconds=whole
    ) as opened:
        yield opened


async def read(model: OpenAIChat, into: list[str | Usage]) -> list[str | Usage]:
    async for item in model.stream(ASK, 100):
        into.append(item)
    return into


async def test_pieces_then_the_total(provider: Provider) -> None:
    provider.turns = [Turn(GOOD)]
    async with chat(provider) as model:
        assert await read(model, []) == ["Red", "\nBlue", Usage(21, 6, 0.35)]
    assert provider.keys == ["bearer the-key"]
    [body] = provider.bodies
    assert body["messages"][1] == {"role": "user", "content": PRIVATE}
    assert (body["model"], body["max_tokens"], body["temperature"]) == (GEMMA, 100, 0)
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize(
    ("model", "setting"),
    [
        (GEMMA, {"chat_template_kwargs": {"enable_thinking": False}}),
        (OSS, {"reasoning_effort": "low"}),
        ("other", {}),
    ],
)
async def test_little_hidden_reasoning(
    provider: Provider, model: str, setting: dict[str, Any]
) -> None:
    provider.turns = [Turn(GOOD)]
    async with chat(provider, model) as opened:
        await read(opened, [])
    names = {"chat_template_kwargs", "reasoning_effort"}
    assert {k: v for k, v in provider.bodies[0].items() if k in names} == setting


async def test_pieces_arrive_as_they_are_written(provider: Provider) -> None:
    provider.turns = [Turn(GOOD[:2], hang=True)]
    async with chat(provider) as model, aclosing(model.stream(ASK, 100)) as pieces:
        assert await asyncio.wait_for(anext(pieces), 3) == "Red"


async def test_no_usage_is_not_an_error(provider: Provider) -> None:
    provider.turns = [Turn([piece("Red", "stop"), "[DONE]"])]
    async with chat(provider) as model:
        assert await read(model, []) == ["Red"]


async def test_counts_of_single_pieces_are_not_taken_for_the_total(provider: Provider) -> None:
    provider.turns = [Turn([*GOOD[:3], "[DONE]"]), Turn([*GOOD[:4], "[DONE]"])]
    async with chat(provider) as model:
        assert await read(model, []) == ["Red", "\nBlue"]
        assert await read(model, []) == ["Red", "\nBlue"]


@pytest.mark.parametrize("text", ["Red", None])
async def test_an_answer_that_needed_more_tokens(provider: Provider, text: str | None) -> None:
    provider.turns = [Turn([piece(text, "length"), piece(finish="length", **count(9, 4, 1.5))])]
    got: list[str | Usage] = []
    async with chat(provider) as model:
        with pytest.raises(ModelCutOff):
            await read(model, got)
    assert got == [*([text] if text else []), Usage(9, 4, 1.5)]
    assert len(provider.bodies) == 1


REASONING = json.dumps({"choices": [{"index": 0, "delta": {"reasoning": "Hmm"}}]})
FAILING = {
    "server error": Turn(status=500, body='{"error": "x"}'),
    "dropped before any event": Turn(drop=True),
    "dropped after hidden reasoning": Turn([REASONING], drop=True),
    "ended without a finish": Turn([piece("")]),
}


@pytest.mark.parametrize("failing", FAILING.values(), ids=FAILING.keys())
async def test_one_retry_before_any_text(provider: Provider, failing: Turn) -> None:
    provider.turns = [failing, Turn(GOOD)]
    async with chat(provider) as model:
        assert await read(model, []) == ["Red", "\nBlue", Usage(21, 6, 0.35)]
    provider.turns = [failing, failing, Turn(GOOD)]
    async with chat(provider) as model:
        with pytest.raises(ModelError):
            await read(model, [])
    assert len(provider.bodies) == 4


@pytest.mark.parametrize(
    "ending",
    [Turn([piece("Red")], drop=True), Turn([piece("Red")]), Turn([piece("Red"), "not json"])],
    ids=["dropped", "no finish", "nonsense"],
)
async def test_no_retry_once_text_was_given(provider: Provider, ending: Turn) -> None:
    provider.turns = [ending, Turn(GOOD)]
    got: list[str | Usage] = []
    async with chat(provider) as model:
        with pytest.raises(ModelError) as caught:
            await read(model, got)
    assert not isinstance(caught.value, ModelCutOff)
    assert got == ["Red"]
    assert len(provider.bodies) == 1


@pytest.mark.parametrize(
    "event",
    [
        "not json",
        "[]",
        "{}",
        '{"choices": 5}',
        '{"choices": [{"delta": {"content": ["a"]}}]}',
        '{"error": {"message": "private words"}}',
    ],
)
async def test_nonsense_is_a_model_error(provider: Provider, event: str) -> None:
    provider.turns = [Turn([event])]
    async with chat(provider) as model:
        with pytest.raises(ModelError) as caught:
            await read(model, [])
    assert str(caught.value) == ""
    assert caught.value.__suppress_context__


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, ModelBusy), (400, ModelError), (401, ModelError), (403, ModelError)],
)
async def test_refusals_are_not_retried(
    provider: Provider, status: int, error: type[ModelError]
) -> None:
    refusal = Turn(status=status, body=json.dumps({"errors": [{"message": PRIVATE}]}))
    provider.turns = [refusal, refusal]
    async with chat(provider) as model:
        with pytest.raises(ModelError) as from_stream:
            await read(model, [])
        with pytest.raises(ModelError) as from_tool:
            await model.choose_tool(ASK, [TOOL])
    for caught in (from_stream, from_tool):
        assert type(caught.value) is error
        assert str(caught.value) == ""
        assert caught.value.__suppress_context__
    assert len(provider.bodies) == 2


@pytest.mark.parametrize(
    "slow",
    [
        Turn(GOOD, wait=30),
        Turn([piece("")], hang=True),
        Turn([REASONING] * 100, pause=0.05),
    ],
    ids=["no reply", "no text", "only hidden reasoning"],
)
async def test_the_first_text_must_come_in_time(provider: Provider, slow: Turn) -> None:
    provider.turns = [slow, Turn(GOOD)]
    async with chat(provider, first=0.3) as model:
        async with asyncio.timeout(3):
            with pytest.raises(ModelError):
                await read(model, [])
    assert len(provider.bodies) == 1


async def test_a_retry_gets_only_the_time_that_is_left(provider: Provider) -> None:
    slow_failure = Turn(status=500, body="{}", wait=0.4)
    provider.turns = [slow_failure, Turn(GOOD, wait=0.4)]
    async with chat(provider, first=0.6) as model:
        with pytest.raises(ModelError):
            await read(model, [])


async def test_the_whole_answer_must_come_in_time(provider: Provider) -> None:
    provider.turns = [Turn([piece("Red")] * 100, pause=0.05)]
    got: list[str | Usage] = []
    async with chat(provider, first=0.3, whole=0.8) as model:
        async with asyncio.timeout(3):
            with pytest.raises(ModelError):
                await read(model, got)
    assert len(got) > 6  # went on after the limit for the first text


async def test_stopping_early_closes_the_connection(provider: Provider) -> None:
    provider.turns = [Turn(GOOD[:2], hang=True)]
    async with chat(provider) as model:
        async with aclosing(model.stream(ASK, 100)) as pieces:
            await anext(pieces)
        await asyncio.wait_for(provider.gone.wait(), 3)


@pytest.mark.parametrize("turn", [Turn(GOOD, wait=30), Turn(GOOD[:2], hang=True)])
async def test_cancelling_closes_the_connection(provider: Provider, turn: Turn) -> None:
    provider.turns = [turn]
    async with chat(provider) as model:
        task = asyncio.create_task(read(model, []))
        await asyncio.wait_for(provider.asked.wait(), 3)
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(provider.gone.wait(), 3)


def whole(message: dict[str, Any]) -> str:
    return json.dumps({"choices": [{"message": message}], **count(67, 18, 1.1)})


def wants(*names: str) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": n, "arguments": '{"a'}} for n in names]


async def test_choosing_a_tool(provider: Provider) -> None:
    provider.turns = [
        Turn(status=500, body="{}"),
        Turn(body=whole({"content": None, "tool_calls": wants("search", "other")})),
        Turn(body=whole({"content": "Hi"})),
        Turn(body=whole({"content": "", "tool_calls": []})),
    ]
    async with chat(provider) as model:
        # Arguments are passed on as they are, even when they aren't valid.
        used = Usage(67, 18, 1.1)
        assert await model.choose_tool(ASK, [TOOL]) == (ToolCall("search", '{"a'), used)
        assert await model.choose_tool(ASK, [TOOL]) == (None, used)
        assert await model.choose_tool(ASK, [TOOL]) == (None, used)
    assert provider.bodies[1]["tools"] == [TOOL]
    assert provider.bodies[1]["max_tokens"] == 500
    assert "stream" not in provider.bodies[1]


@pytest.mark.parametrize(
    "turns",
    [
        [Turn(body="no")],
        [Turn(body='{"choices": [{"message": {"tool_calls": [{"function": {}}]}}]}')],
        [Turn(body="{}", wait=30)],
        [Turn(status=500, body="{}")] * 2,
    ],
    ids=["not json", "no name", "too slow", "fails twice"],
)
async def test_no_usable_choice(provider: Provider, turns: list[Turn]) -> None:
    provider.turns = [*turns]
    async with chat(provider, first=0.5) as model:
        async with asyncio.timeout(3):
            with pytest.raises(ModelError) as caught:
                await model.choose_tool(ASK, [TOOL])
    assert caught.value.__suppress_context__
    assert not provider.turns


async def test_the_model_from_the_settings() -> None:
    env = {"DATABASE_URL": "postgresql://x/y"}
    async with open_chat(load_settings(env)) as model:
        assert isinstance(model, FakeModel)
        assert [x async for x in model.stream(ASK, 10) if isinstance(x, str)]
        assert [x async for x in model.stream(ASK, 10) if isinstance(x, str)]
    env |= {
        "CASE_LLM_PROVIDER": "cloudflare",
        "CASE_LLM_BASE_URL": "https://example.org/v1",
        "CASE_LLM_MODEL": GEMMA,
        "CASE_LLM_API_KEY": "k",
    }
    async with open_chat(load_settings(env)) as model:
        assert isinstance(model, OpenAIChat)
        assert (model._first_seconds, model._seconds, model.name) == (20, 60, GEMMA)


@pytest.mark.parametrize(
    ("turns", "paid"),
    [
        ([Turn(status=429, body="{}")], 0),
        ([Turn(status=400, body="{}")], 0),
        ([Turn(status=401, body="{}")], 0),
        ([Turn(status=500, body="{}"), Turn(status=429, body="{}")], 1),
        ([Turn(status=500, body="{}"), Turn(status=400, body="{}")], 1),
        ([Turn(status=500, body="{}"), Turn(status=500, body="{}")], 2),
    ],
)
async def test_how_many_tries_may_have_cost_something(
    provider: Provider, turns: list[Turn], paid: int
) -> None:
    provider.turns = [*turns, *turns]
    async with chat(provider) as model:
        with pytest.raises(ModelError) as from_stream:
            await read(model, [])
        with pytest.raises(ModelError) as from_tool:
            await model.choose_tool(ASK, [TOOL])
    assert (from_stream.value.paid, from_tool.value.paid) == (paid, paid)


@pytest.mark.parametrize("failures", [0, 1])
async def test_a_reply_tells_of_the_try_before_it(provider: Provider, failures: int) -> None:
    failed = [Turn(status=500, body="{}")] * failures
    provider.turns = [*failed, Turn(GOOD), *failed, Turn(body=whole({"content": "Hi"}))]
    async with chat(provider) as model:
        usage = (await read(model, []))[-1]
        _, used = await model.choose_tool(ASK, [TOOL])
    assert isinstance(usage, Usage)
    assert used
    assert (usage.lost, used.lost) == (failures, failures)
