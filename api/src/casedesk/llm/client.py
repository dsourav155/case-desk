"""What the app needs from a model provider, real or fake."""

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int = 0


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: str  # JSON exactly as the model wrote it, so it may be invalid


class ModelError(Exception):
    """The provider failed. Carries no provider text, so none can reach users or logs."""


class ModelBusy(ModelError):
    """The provider's rate limit or daily allowance was reached."""


class ChatModel(Protocol):
    def stream(self, messages: Sequence[Message], max_tokens: int) -> AsyncIterator[str | Usage]:
        """Pieces of text, then the usage if the provider reports it."""
        ...

    async def choose_tool(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, object]]
    ) -> tuple[ToolCall | None, Usage | None]: ...


class Embedder(Protocol):
    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]: ...
