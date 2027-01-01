"""Turns text into vectors, with Ollama on the laptop or Cloudflare when live."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Self

import openai
from pydantic import AfterValidator, BaseModel, Field, FiniteFloat, ValidationError

from casedesk.config import Settings
from casedesk.llm.chat import may_cost
from casedesk.llm.client import Embedder, ModelBusy, ModelError, Usage
from casedesk.llm.fake import FakeEmbedder

DIMENSIONS = 1024  # fixed by the database column
OLLAMA_URL = "http://127.0.0.1:11434/v1"
CLOUDFLARE_NAMES = {"bge-m3": "@cf/baai/bge-m3"}


def _not_all_zero(vector: list[float]) -> list[float]:
    if not any(vector):
        raise ValueError("it has no direction, so it can't be compared")
    return vector


class _Item(BaseModel):
    index: int
    embedding: Annotated[
        list[FiniteFloat],
        Field(min_length=DIMENSIONS, max_length=DIMENSIONS),
        AfterValidator(_not_all_zero),
    ]


class _Usage(BaseModel):
    prompt_tokens: int = 0


class _Reply(BaseModel):
    data: list[_Item]
    usage: _Usage | None = None


class OpenAIEmbedder:
    """Works with any provider that copies OpenAI's API. Use with `async with`."""

    def __init__(self, base_url: str, api_key: str, model: str, *, seconds: float = 60) -> None:
        # Its own retries are off: it also retries when the allowance is used up.
        self._client = openai.AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            max_retries=0,
            timeout=openai.Timeout(seconds, connect=5),
        )
        self._model = model
        self._seconds = seconds

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.close()

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        """One vector per text, in the same order."""
        # `from None`: the original error may quote the text or the provider.
        lost = 0
        try:
            async with asyncio.timeout(self._seconds):
                try:
                    found = await self._ask(texts)
                except (openai.APIConnectionError, openai.InternalServerError):
                    lost = 1
                    found = await self._ask(texts)
            reply = _Reply.model_validate_json(found)
        except openai.RateLimitError:
            raise ModelBusy(paid=lost) from None
        except (openai.OpenAIError, TimeoutError, ValidationError) as error:
            raise ModelError(paid=lost + may_cost(error)) from None
        items = sorted(reply.data, key=lambda item: item.index)
        if [item.index for item in items] != list(range(len(texts))):
            raise ModelError(paid=lost + 1)
        # Cloudflare doesn't report tokens for embeddings. English has about 4 letters per token.
        tokens = (reply.usage and reply.usage.prompt_tokens) or sum(len(t) // 4 + 1 for t in texts)
        return [item.embedding for item in items], Usage(tokens, lost=lost)

    async def _ask(self, texts: Sequence[str]) -> bytes:
        reply = await self._client.embeddings.with_raw_response.create(
            model=self._model, input=list(texts), encoding_format="float"
        )
        return reply.content


@asynccontextmanager
async def open_embedder(settings: Settings) -> AsyncIterator[Embedder]:
    if settings.embed_provider == "fake":
        yield FakeEmbedder()
        return
    if settings.embed_provider == "ollama":
        # Needs no key, and must never be sent the live one.
        url, key, model = OLLAMA_URL, "ollama", settings.embed_model
    else:
        assert settings.llm_base_url  # noqa: S101  (settings refuse to load without them)
        assert settings.llm_api_key  # noqa: S101
        url, key = settings.llm_base_url, settings.llm_api_key.get_secret_value()
        model = CLOUDFLARE_NAMES.get(settings.embed_model, settings.embed_model)
    async with OpenAIEmbedder(url, key, model) as embedder:
        yield embedder
