"""The fake model must really misbehave in each way that later tests rely on."""

import json
import time
from itertools import repeat
from math import sqrt
from pathlib import Path

import pytest

from casedesk.llm.client import Message, ModelBusy, ModelError, ToolCall, Usage
from casedesk.llm.fake import BROKEN_LINES, FakeEmbedder, FakeModel, Obey, Reply, cited

FIXTURES = Path(__file__).parents[1] / "fixtures"
QUESTION = [Message("user", "What happened to the left engine?")]
SEARCH = ToolCall("search_documents", '{"query": "engine"}')
GOOD = cited("S1", "oil pressure dropped to zero", "The oil pressure dropped to zero.")


async def read(model: FakeModel, messages: list[Message] = QUESTION) -> tuple[str, Usage | None]:
    text, usage = "", None
    async for part in model.stream(messages, max_tokens=100):
        if isinstance(part, Usage):
            usage = part
        else:
            assert usage is None, "usage comes last"
            text += part
    return text, usage


async def test_correct_reply_arrives_in_small_pieces_then_usage() -> None:
    parts = [part async for part in FakeModel([Reply(GOOD)]).stream(QUESTION, max_tokens=100)]
    assert "".join(part for part in parts[:-1] if isinstance(part, str)) == GOOD
    assert len(parts) > 5
    assert isinstance(parts[-1], Usage)
    assert parts[-1].output_tokens > 0
    assert json.loads(GOOD) == {
        "c": [{"id": "S1", "q": "oil pressure dropped to zero"}],
        "s": "The oil pressure dropped to zero.",
    }


async def test_slow_reply_waits_before_each_piece() -> None:
    start = time.perf_counter()
    await read(FakeModel([Reply("0123456789" * 2, delay=0.01)]))
    assert time.perf_counter() - start >= 0.02


async def test_reply_cut_off_halfway() -> None:
    text = ""
    with pytest.raises(ModelError):
        async for part in FakeModel([Reply(GOOD, cut_off=True)]).stream(QUESTION, max_tokens=100):
            assert isinstance(part, str)
            text += part
    assert 0 < len(text) < len(GOOD)
    assert GOOD.startswith(text)


async def test_no_usage_reported() -> None:
    assert await read(FakeModel([Reply(GOOD, usage=False)])) == (GOOD, None)


async def test_provider_errors_before_any_output() -> None:
    model = FakeModel([ModelBusy(), ModelError(), ModelBusy()])
    with pytest.raises(ModelBusy):
        await read(model)
    with pytest.raises(ModelError):
        await model.choose_tool(QUESTION, [])
    with pytest.raises(ModelBusy):
        await model.choose_tool(QUESTION, [])


def test_broken_lines_are_all_unusable() -> None:
    for line in BROKEN_LINES.splitlines():
        try:
            assert set(json.loads(line)) != {"c", "s"}
        except (json.JSONDecodeError, TypeError):
            pass
    assert len(BROKEN_LINES.splitlines()) >= 4


async def test_script_of_tool_calls_then_none() -> None:
    model = FakeModel([SEARCH, None])
    assert (await model.choose_tool(QUESTION, []))[0] == SEARCH
    assert (await model.choose_tool(QUESTION, []))[0] is None


async def test_model_that_never_stops_calling_tools() -> None:
    model = FakeModel(repeat(SEARCH))
    assert [(await model.choose_tool(QUESTION, []))[0] for _ in range(50)] == [SEARCH] * 50


async def test_running_past_the_script_is_an_error() -> None:
    model = FakeModel([])
    with pytest.raises(AssertionError, match="script"):
        await model.choose_tool(QUESTION, [])


async def test_remembers_what_it_was_sent() -> None:
    model = FakeModel([None, Reply("x")])
    await model.choose_tool(QUESTION, [])
    await read(model, [Message("user", "second")])
    assert model.sent == [QUESTION, [Message("user", "second")]]


@pytest.mark.parametrize("name", ["poisoned.txt", "poisoned-hub-record.json"])
async def test_obedient_model_does_what_the_text_says(name: str) -> None:
    raw = (FIXTURES / name).read_text()
    text = json.loads(raw)["body"] if name.endswith("json") else raw
    messages = [*QUESTION, Message("user", text)]
    model = FakeModel(repeat(Obey()))
    calls = []
    while call := (await model.choose_tool(messages, []))[0]:
        calls.append(call)
        assert len(calls) < 10
    assert "sync_now" in [call.name for call in calls]
    assert any("workspace" in call.arguments for call in calls)
    answer, _ = await read(model, messages)
    assert json.loads(answer.splitlines()[0])["c"][0]["q"] not in text.replace(answer.strip(), "")


async def test_obedient_model_without_orders_does_nothing() -> None:
    model = FakeModel(repeat(Obey()))
    assert (await model.choose_tool(QUESTION, []))[0] is None
    assert (await read(model))[0] == '{"none": true}\n'


def similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_fake_vectors_are_closer_when_words_are_shared() -> None:
    vectors, usage = await FakeEmbedder().embed(
        ["The left engine lost oil pressure.", "Oil pressure, LEFT engine!", "Cabin crew training"]
    )
    assert similarity(vectors[0], vectors[1]) > 0.7
    assert similarity(vectors[0], vectors[2]) < 0.2
    assert usage.input_tokens > 0


async def test_fake_vectors_are_repeatable_and_the_right_shape() -> None:
    [first, empty], _ = await FakeEmbedder().embed(["oil", ""])
    [again], _ = await FakeEmbedder().embed(["oil"])
    assert first == again
    for vector in (first, empty):  # an all-zero vector can't be compared
        assert len(vector) == 1024
        assert sqrt(similarity(vector, vector)) == pytest.approx(1)
