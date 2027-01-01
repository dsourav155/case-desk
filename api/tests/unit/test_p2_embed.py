import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from casedesk.config import Settings, load_settings
from casedesk.llm.client import ModelBusy, ModelError
from casedesk.llm.embed import OpenAIEmbedder, open_embedder
from casedesk.llm.fake import FakeEmbedder
from casedesk.log import JsonFormatter

PRIVATE = "private words"
DB = {"DATABASE_URL": "postgresql://api:api@127.0.0.1/x"}


def vector(first: float) -> list[float]:
    return [first] + [0.5] * 1023


def reply(*items: tuple[int, list[Any]], **more: object) -> bytes:
    data = [{"index": index, "embedding": values} for index, values in items]
    return json.dumps({"data": data, **more}).encode()


class Provider:
    """A real local web server. Gives the prepared replies in turn, then repeats the last."""

    def __init__(self) -> None:
        self.replies: list[tuple[int, bytes]] = []
        self.headers: dict[str, str] = {}
        self.delay = 0.0
        self.drip = False
        self.requests: list[tuple[str, dict[str, str], Any]] = []
        self.url = ""

    async def answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
        headers = {k.lower(): v for k, _, v in (line.partition(": ") for line in head[1:]) if k}
        body = json.loads(await reader.readexactly(int(headers["content-length"])))
        self.requests.append((head[0], headers, body))
        await asyncio.sleep(self.delay)
        status, content = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        extra = "".join(f"{name}: {value}\r\n" for name, value in self.headers.items())
        writer.write(
            f"HTTP/1.1 {status} X\r\ncontent-type: application/json\r\nconnection: close\r\n"
            f"{extra}content-length: {len(content)}\r\n\r\n".encode()
        )
        while self.drip and content and not writer.is_closing():
            writer.write(content[:1])
            content = content[1:]
            await asyncio.sleep(0.05)
        writer.write(content)
        writer.close()


@pytest.fixture
async def provider() -> AsyncIterator[Provider]:
    provider = Provider()
    async with await asyncio.start_server(provider.answer, "127.0.0.1", 0) as server:
        provider.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        yield provider


@asynccontextmanager
async def embedder(provider: Provider, seconds: float = 5) -> AsyncIterator[OpenAIEmbedder]:
    async with OpenAIEmbedder(provider.url, "the-key", "the-model", seconds=seconds) as opened:
        yield opened


async def test_vectors_come_back_in_the_order_of_the_texts(provider: Provider) -> None:
    provider.replies = [
        (200, reply((1, vector(2)), (0, vector(1)), usage={"prompt_tokens": 7, "total_tokens": 7}))
    ]
    async with embedder(provider) as model:
        vectors, usage = await model.embed(["one", "two"])
    assert [v[0] for v in vectors] == [1, 2]
    assert usage.input_tokens == 7
    [(line, headers, body)] = provider.requests
    assert line.startswith("POST /v1/embeddings ")
    assert headers["authorization"] == "Bearer the-key"
    assert body == {"model": "the-model", "input": ["one", "two"], "encoding_format": "float"}


@pytest.mark.parametrize("more", [{}, {"usage": None}, {"usage": {"prompt_tokens": 0}}])
async def test_tokens_are_estimated_when_not_reported(
    provider: Provider, more: dict[str, object]
) -> None:
    provider.replies = [(200, reply((0, vector(1)), **more))]
    async with embedder(provider) as model:
        _, usage = await model.embed(["x" * 400])
    assert 100 <= usage.input_tokens <= 200


@pytest.mark.parametrize(
    "content",
    [
        reply((0, [0.5] * 1023), (1, vector(1))),
        reply((0, [0.5] * 1025), (1, vector(1))),
        reply((0, vector(1))),
        reply((0, vector(1)), (1, vector(1)), (2, vector(1))),
        reply((0, vector(1)), (0, vector(1))),
        reply((0, vector(1)), (1, vector(float("nan")))),
        reply((0, vector(1)), (1, [0.0] * 1024)),
        reply((0, vector(1)), (1, [PRIVATE] * 1024)),
        b"{}",
        b"[]",
        b"<html>private words</html>",
        b"",
    ],
    ids=[
        "too-short", "too-long", "one-missing", "one-extra", "same-twice", "not-a-number",
        "all-zero", "text", "empty-object", "list", "web-page", "nothing",
    ],
)  # fmt: skip
async def test_bad_reply_is_refused(provider: Provider, content: bytes) -> None:
    provider.replies = [(200, content)]
    async with embedder(provider) as model:
        with pytest.raises(ModelError) as caught:
            await model.embed(["one", "two"])
    assert PRIVATE not in repr(caught.value)


@pytest.mark.parametrize(
    ("status", "error", "requests"),
    [
        (429, ModelBusy, 1),  # the daily allowance doesn't come back within seconds
        (500, ModelError, 2),
        (503, ModelError, 2),
        (400, ModelError, 1),
        (401, ModelError, 1),
        (404, ModelError, 1),
    ],
)
async def test_provider_errors(
    provider: Provider, status: int, error: type[ModelError], requests: int
) -> None:
    provider.replies = [(status, json.dumps({"error": {"message": PRIVATE}}).encode())]
    async with embedder(provider) as model:
        with pytest.raises(ModelError) as caught:
            await model.embed(["one"])
    assert type(caught.value) is error
    assert str(caught.value) == ""
    assert len(provider.requests) == requests


async def test_busy_provider_cannot_make_us_wait(provider: Provider) -> None:
    provider.replies = [(429, b"{}")]
    provider.headers = {"retry-after": "30"}
    async with embedder(provider) as model, asyncio.timeout(2):
        with pytest.raises(ModelBusy):
            await model.embed(["one"])


async def test_second_try_can_succeed(provider: Provider) -> None:
    provider.replies = [(500, b""), (200, reply((0, vector(1))))]
    async with embedder(provider) as model:
        [found], _ = await model.embed(["one"])
    assert found == vector(1)


async def test_slow_provider_is_given_up(provider: Provider) -> None:
    provider.replies = [(200, reply((0, vector(1))))]
    provider.delay = 1.5
    async with embedder(provider, seconds=0.2) as model, asyncio.timeout(1):
        with pytest.raises(ModelError):
            await model.embed(["one"])


async def test_provider_that_never_quite_finishes_is_given_up(provider: Provider) -> None:
    provider.replies = [(200, reply((0, vector(1))))]
    provider.drip = True
    async with embedder(provider, seconds=0.3) as model, asyncio.timeout(1):
        with pytest.raises(ModelError):
            await model.embed(["one"])


async def test_provider_that_is_down() -> None:
    async with OpenAIEmbedder("http://127.0.0.1:1/v1", "k", "m", seconds=5) as model:
        with pytest.raises(ModelError):
            await model.embed(["one"])


async def test_nothing_private_is_logged(
    provider: Provider, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    provider.replies = [(500, PRIVATE.encode())]
    async with embedder(provider) as model:
        try:
            await model.embed([PRIVATE])
        except ModelError:
            logging.getLogger("casedesk.test").exception("intake_failed")
    lines = [JsonFormatter().format(record) for record in caplog.records]
    assert any('"error": "ModelError"' in line for line in lines)
    assert not any(PRIVATE in line or "the-key" in line for line in lines)


def settings(**values: str) -> Settings:
    return load_settings(DB | {f"CASE_{name}": value for name, value in values.items()})


CLOUD = {"LLM_BASE_URL": "https://llm.example/v1", "LLM_API_KEY": "cloud-key"}


async def test_the_settings_choose_the_provider() -> None:
    async with open_embedder(settings()) as model:
        assert isinstance(model, FakeEmbedder)
    async with open_embedder(settings(EMBED_PROVIDER="cloudflare", **CLOUD)) as model:
        assert isinstance(model, OpenAIEmbedder)
        assert str(model._client.base_url) == "https://llm.example/v1/"
        assert (model._client.api_key, model._model) == ("cloud-key", "@cf/baai/bge-m3")


async def test_laptop_model_never_gets_the_cloud_key() -> None:
    async with open_embedder(settings(EMBED_PROVIDER="ollama", **CLOUD)) as model:
        assert isinstance(model, OpenAIEmbedder)
        assert str(model._client.base_url) == "http://127.0.0.1:11434/v1/"
        assert model._client.api_key != "cloud-key"
        assert model._model == "bge-m3"


@pytest.mark.parametrize(
    ("statuses", "paid"), [((429,), 0), ((400,), 0), ((500, 429), 1), ((500, 500), 2)]
)
async def test_how_many_tries_may_have_cost_something(
    provider: Provider, statuses: tuple[int, ...], paid: int
) -> None:
    provider.replies = [(status, b"{}") for status in statuses]
    async with embedder(provider) as model:
        with pytest.raises(ModelError) as caught:
            await model.embed(["one"])
    assert caught.value.paid == paid


async def test_a_reply_tells_of_the_try_before_it(provider: Provider) -> None:
    provider.replies = [(500, b""), (200, reply((0, vector(1))))]
    async with embedder(provider) as model:
        assert (await model.embed(["one"]))[1].lost == 1
