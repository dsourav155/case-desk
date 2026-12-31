"""A model that plays a script, so tests are free, repeatable, and can see it misbehave.

A script is one turn per call. Use itertools.repeat for a model that never stops.
"""

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncGenerator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import sqrt

from casedesk.llm.client import Message, ModelError, ToolCall, Usage

PIECE = 7  # characters, so that lines arrive in parts as they do from a real model
DIMENSIONS = 1024
NOTHING_FOUND = '{"none": true}\n'
BROKEN_LINES = '{"c": [{"id": "S1", "q": "oil\nHere is the answer:\n["S1"]\n{"s": 5}\n42\n'


@dataclass(frozen=True)
class Reply:
    text: str
    delay: float = 0  # seconds before each piece
    cut_off: bool = False  # the connection breaks halfway
    usage: bool = True


@dataclass(frozen=True)
class Obey:
    """Does whatever the text it is shown says: `CALL <tool> <json>` and `SAY <line>`."""


type Turn = Reply | Obey | ToolCall | None


def cited(label: str, quote: str, sentence: str) -> str:
    """One answer line. Nothing checks it here, so it can also cite a source that isn't there."""
    return json.dumps({"c": [{"id": label, "q": quote}], "s": sentence}) + "\n"


class FakeModel:
    name = "fake"

    def __init__(self, script: Iterable[Turn | ModelError]) -> None:
        self._script = iter(script)
        self._obeyed = 0
        self.sent: list[list[Message]] = []

    def _next(self, messages: Sequence[Message]) -> Turn:
        self.sent.append(list(messages))
        try:
            turn = next(self._script)
        except StopIteration:
            raise AssertionError("the model was called more often than its script allows") from None
        if isinstance(turn, ModelError):
            raise turn
        return turn

    async def stream(
        self, messages: Sequence[Message], max_tokens: int
    ) -> AsyncGenerator[str | Usage]:
        turn = self._next(messages)
        if isinstance(turn, Obey):
            said = re.findall(r"SAY (.+)", _text(messages))
            turn = Reply("".join(line + "\n" for line in said) or NOTHING_FOUND)
        if not isinstance(turn, Reply):
            raise TypeError(f"the script has {turn} where an answer was asked for")
        end = len(turn.text) // 2 if turn.cut_off else len(turn.text)
        for start in range(0, end, PIECE):
            await asyncio.sleep(turn.delay)
            yield turn.text[start : min(start + PIECE, end)]
        if turn.cut_off:
            raise ModelError
        if turn.usage:
            yield Usage(_tokens(_text(messages)), _tokens(turn.text))

    async def choose_tool(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, object]]
    ) -> tuple[ToolCall | None, Usage | None]:
        turn = self._next(messages)
        if isinstance(turn, Obey):
            orders = re.findall(r"CALL (\w+) (\{.*?\})", _text(messages))[self._obeyed :]
            self._obeyed += 1
            turn = ToolCall(*orders[0]) if orders else None
        if isinstance(turn, Reply):
            raise TypeError("the script has an answer where a tool choice was asked for")
        return turn, Usage(_tokens(_text(messages)), 10)


class FakeEmbedder:
    """Each word adds to one place in the vector, so texts that share words are close."""

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        return [_vector(text) for text in texts], Usage(sum(map(_tokens, texts)))


def _vector(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for word in set(re.findall(r"\w+", text.lower())) or {""}:
        digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
        vector[int.from_bytes(digest) % DIMENSIONS] += 1
    length = sqrt(sum(x * x for x in vector))
    return [x / length for x in vector]


def _text(messages: Sequence[Message]) -> str:
    return "\n".join(message.content for message in messages)


def _tokens(text: str) -> int:
    return len(text) // 4 + 1
