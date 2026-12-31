"""The real hub with our own key. It prints no content, and changes nothing."""

import json
import os
import time

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from casedesk.answer.hub import SECONDS, WRAPPED, Hub, LiveItems, _Capped
from casedesk.core.policy import Days, Item

pytestmark = pytest.mark.live
WAKE_SECONDS = 120  # free hosting sleeps


@pytest.fixture(scope="module")
def hub() -> Hub:
    url, key = os.environ.get("CASE_HUB_URL"), os.environ.get("CASE_HUB_KEY")
    if not url or not key:
        pytest.fail("set CASE_HUB_URL and CASE_HUB_KEY in .env")
    end = time.monotonic() + WAKE_SECONDS
    while time.monotonic() < end:
        try:
            if httpx2.get(url.removesuffix("/mcp") + "/health", timeout=30).status_code == 200:
                return Hub(url, key)
        except httpx2.HTTPError:
            pass
        time.sleep(2)
    pytest.fail("the hub did not wake up")


async def test_it_can_be_read(hub: Hub) -> None:
    live = LiveItems(hub, set())
    await live.runs["hub_recent_changes"](Days(days=30))
    assert live.changes, "nothing changed in 30 days: has the hub synced this workspace?"
    await live.runs["hub_get_item"](Item(id=live.changes[0].id))
    assert live.best


async def test_the_key_can_only_read(hub: Hub) -> None:
    """Asked directly, because our own client hides why the hub says no."""
    async with (
        httpx2.AsyncClient(transport=_Capped(), headers=hub._headers, timeout=SECONDS) as http,
        Client(
            streamable_http_client(hub._url, http_client=http),
            mode="legacy",
            validate_tool_results=False,
        ) as client,
    ):
        result = await client.call_tool("sync_now", {"source_id": "none"})
    [content] = result.content
    assert isinstance(content, TextContent)
    assert json.loads(content.text)["code"] == "FORBIDDEN"


async def test_the_key_sees_only_public_sources(hub: Hub) -> None:
    """Web feeds are public. A calendar never is, and a repository may not be."""
    found = WRAPPED.fullmatch(await hub.call("list_sources", {}))
    assert found
    kinds = {source["kind"] for source in json.loads(found[1])}
    assert kinds == {"crawl"}
