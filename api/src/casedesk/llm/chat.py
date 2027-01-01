"""Writes answers and chooses tools, with any provider that copies OpenAI's chat API."""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from itertools import repeat
from typing import Self

import openai
from pydantic import BaseModel, Field

from casedesk.config import Settings
from casedesk.llm.client import (
    TRIES,
    ChatModel,
    Message,
    ModelBusy,
    ModelCutOff,
    ModelError,
    ToolCall,
    Usage,
)
from casedesk.llm.fake import FakeModel, Obey

# Asked for directly: the library's typed version guesses its way through odd replies, and
# they are checked here instead.
PATH = "/chat/completions"
CONNECT_SECONDS = 5
TOOL_TOKENS = 500
# Hidden reasoning costs output tokens, and can use up all of them before the first word.
LITTLE_REASONING: dict[str, dict[str, object]] = {
    "@cf/google/gemma-4-26b-a4b-it": {"chat_template_kwargs": {"enable_thinking": False}},
    "@cf/zai-org/glm-4.7-flash": {"chat_template_kwargs": {"enable_thinking": False}},
    "@cf/openai/gpt-oss-120b": {"reasoning_effort": "low"},
}


class _Function(BaseModel):
    name: str
    arguments: str


class _ToolCall(BaseModel):
    function: _Function


class _Text(BaseModel):
    content: str | None = None
    tool_calls: list[_ToolCall] | None = None


class _Choice(BaseModel):
    delta: _Text = _Text()
    message: _Text = _Text()
    finish_reason: str | None = None


class _Usage(BaseModel):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    neurons: float | None = Field(None, ge=0, allow_inf_nan=False)


class _Reply(BaseModel):
    """A whole reply, or one piece of a streamed one. Only the parts that are used."""

    choices: list[_Choice]
    usage: _Usage | None = None

    def total(self) -> Usage | None:
        if self.usage is None or self.usage.prompt_tokens == 0:
            return None  # every prompt has tokens, so this can't be the total
        return Usage(self.usage.prompt_tokens, self.usage.completion_tokens, self.usage.neurons)


class _Broken(Exception):
    """The reply ended without saying that it was finished."""


_WORTH_A_RETRY = (openai.APIConnectionError, openai.InternalServerError, _Broken)
# ValueError covers replies that aren't JSON or don't have the expected shape.
_FAILURES = (openai.OpenAIError, TimeoutError, ValueError, _Broken)


def may_cost(error: Exception) -> int:
    """Whether the provider may have done the work. Not if it refused the request."""
    return not (isinstance(error, openai.APIStatusError) and error.status_code < 500)


class OpenAIChat:
    """Use with `async with`. Errors carry no provider text: it may quote what was sent."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        first_seconds: float = 20,
        seconds: float = 60,
    ) -> None:
        # Its own retries are off: it also retries when the allowance is used up.
        self._client = openai.AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            max_retries=0,
            timeout=openai.Timeout(seconds, connect=CONNECT_SECONDS),
        )
        self.name = model
        self._first_seconds = first_seconds
        self._seconds = seconds

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.close()

    async def stream(
        self, messages: Sequence[Message], max_tokens: int
    ) -> AsyncGenerator[str | Usage]:
        """Pieces of text, then the usage. Read it inside `aclosing`.

        Raises ModelCutOff, after the usage, if the answer needed more than `max_tokens`.
        """
        now = asyncio.get_running_loop().time()
        first, end = now + self._first_seconds, now + self._seconds
        body = self._body(messages, max_tokens) | {
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        started = False
        try:
            for lost in range(TRIES):
                usage = finish = None
                try:
                    async with asyncio.timeout_at(first):
                        stream = await self._client.post(
                            PATH,
                            body=body,
                            cast_to=object,
                            stream=True,
                            stream_cls=openai.AsyncStream[object],
                        )
                    async with stream:
                        while True:
                            # Around each wait, not the whole loop: a time limit that is open
                            # during a yield would interrupt whoever is reading.
                            async with asyncio.timeout_at(end if started else first):
                                chunk = await anext(stream, None)
                            if chunk is None:
                                break
                            piece = _Reply.model_validate(chunk)
                            # Cloudflare sends a count with every piece. The last is the total.
                            usage = piece.total() if piece.usage else usage
                            for choice in piece.choices[:1]:
                                finish = choice.finish_reason or finish
                                if choice.delta.content:
                                    started = True
                                    yield choice.delta.content
                    if finish is None:
                        raise _Broken
                    break
                except _WORTH_A_RETRY:
                    if started or lost == TRIES - 1:
                        raise
        except openai.RateLimitError:
            raise ModelBusy(paid=lost) from None
        except _FAILURES as error:
            raise ModelError(paid=lost + may_cost(error)) from None
        if usage:
            yield replace(usage, lost=lost)
        if finish == "length":
            raise ModelCutOff

    async def choose_tool(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, object]]
    ) -> tuple[ToolCall | None, Usage | None]:
        """The first tool the model asks for, or None if it asks for none."""
        body = self._body(messages, TOOL_TOKENS) | {"tools": list(tools)}
        lost = 0
        try:
            async with asyncio.timeout(self._first_seconds):
                try:
                    found = await self._ask(body)
                except _WORTH_A_RETRY:
                    lost = 1
                    found = await self._ask(body)
            reply = _Reply.model_validate(found)
            calls = reply.choices[0].message.tool_calls if reply.choices else None
        except openai.RateLimitError:
            raise ModelBusy(paid=lost) from None
        except _FAILURES as error:
            raise ModelError(paid=lost + may_cost(error)) from None
        call = ToolCall(calls[0].function.name, calls[0].function.arguments) if calls else None
        usage = reply.total()
        return call, usage and replace(usage, lost=lost)

    async def _ask(self, body: dict[str, object]) -> object:
        return await self._client.post(PATH, body=body, cast_to=object)

    def _body(self, messages: Sequence[Message], max_tokens: int) -> dict[str, object]:
        return {
            "model": self.name,
            "messages": [asdict(message) for message in messages],
            "max_tokens": max_tokens,
            "temperature": 0,
        } | LITTLE_REASONING.get(self.name, {})


@asynccontextmanager
async def open_chat(settings: Settings) -> AsyncIterator[ChatModel]:
    if settings.llm_provider == "fake":
        yield FakeModel(repeat(Obey()))
        return
    assert settings.llm_base_url  # noqa: S101  (settings refuse to load without them)
    assert settings.llm_api_key  # noqa: S101
    assert settings.llm_model  # noqa: S101
    key = settings.llm_api_key.get_secret_value()
    async with OpenAIChat(settings.llm_base_url, key, settings.llm_model) as chat:
        yield chat
