"""Reads live items, such as articles and issues, from the integration hub.

They are written by strangers: everything here is checked, and only a few fields are kept. The
hub gets a few words, an id or a time from us, and never text from a document.
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from casedesk.core.evidence import GAP, LiveItem
from casedesk.core.loop import ToolFailed, ToolUnavailable
from casedesk.core.policy import HUB_CHANGES, HUB_SEARCH, OPEN_ITEM, Days, Item, Run, Words
from casedesk.intake.read import clean

SECONDS = 9  # less than a step has, so a slow hub doesn't look like our own limit
MAX_RESULT = 16 * 1024  # bytes, as the hub promises
MAX_REPLY = 48 * 1024  # with everything around the result. Quote marks in it can double its size
WAKE_SECONDS = 5  # starting takes about a minute, so whoever asks has to ask again anyway
WAKE_AGAIN = 3  # seconds in which everyone gets the same answer
RESULTS = 5
CHANGES = 10
MAX_QUERY = 200  # characters
MAX_TITLE = 300
MAX_TEXT = 4000  # characters, so that one long article leaves room for other sources
MAX_ADDRESS = 2000

log = logging.getLogger(__name__)


# --- The connection ---


class _TooLarge(Exception):
    pass


class _Capped(httpx2.AsyncBaseTransport):
    """Stops reading a reply that is too large, instead of keeping all of it in memory."""

    def __init__(self) -> None:
        self._transport = httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        # It would be small on the way here and could be huge afterwards.
        request.headers["accept-encoding"] = "identity"
        if request.method == "DELETE":
            # The library labels its goodbye as JSON although it is empty. The hub refuses that,
            # keeps the session open, and after ten of them lets nobody in.
            request.headers.pop("content-type", None)
        response = await self._transport.handle_async_request(request)
        if response.headers.get("content-encoding", "identity") != "identity":
            await response.aclose()
            raise _TooLarge
        return httpx2.Response(
            response.status_code,
            headers=response.headers,
            stream=_Counted(response),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self._transport.aclose()


class _Counted(httpx2.AsyncByteStream):
    def __init__(self, response: httpx2.Response) -> None:
        self._response = response
        self._read = 0

    def _count(self, size: int) -> None:
        self._read += size
        if self._read > MAX_REPLY:
            raise _TooLarge

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for piece in self._response.aiter_raw():
            self._count(len(piece))
            yield piece

    async def aclose(self) -> None:
        await self._response.aclose()


class Hub:
    """A new connection for each call: they are rare, and none is left open or found broken."""

    def __init__(self, url: str, key: str) -> None:
        self._url = url
        self._headers = {"Authorization": f"Bearer {key}"}
        self._waking: asyncio.Task[bool] | None = None
        self._woken_at = 0.0

    async def is_awake(self) -> bool:
        """Asking also wakes it: on free hosting it sleeps when nobody needs it.

        However many people ask, the hub gets one request.
        """
        now = asyncio.get_running_loop().time()
        if self._waking is None or (self._waking.done() and now - self._woken_at >= WAKE_AGAIN):
            self._waking = asyncio.create_task(self._wake())
            self._woken_at = now
        return await asyncio.shield(self._waking)  # one who leaves doesn't stop it for the others

    async def _wake(self) -> bool:
        """Needs no key, so none is sent."""
        address = self._url.removesuffix("/mcp") + "/health"
        try:
            async with (
                asyncio.timeout(WAKE_SECONDS),
                httpx2.AsyncClient(timeout=WAKE_SECONDS) as http,
                http.stream("GET", address) as reply,
            ):
                kind = str(reply.headers.get("content-type", ""))
                # While it starts, the host may send a page of its own.
                return reply.status_code == 200 and kind.startswith("application/json")
        except (httpx2.HTTPError, TimeoutError):
            return False

    async def call(self, tool: str, arguments: dict[str, object]) -> str:
        """The text of the result. Raises ToolUnavailable, or ToolFailed if the hub says no."""
        try:
            async with (
                asyncio.timeout(SECONDS),
                httpx2.AsyncClient(
                    transport=_Capped(), headers=self._headers, timeout=SECONDS
                ) as http,
                Client(
                    streamable_http_client(self._url, http_client=http),
                    mode="legacy",  # what the hub speaks, so there is no need to ask first
                    validate_tool_results=False,  # it would fetch the list of tools for that
                ) as client,
            ):
                result = await client.call_tool(tool, arguments)
        except Exception:  # many kinds, often several in a group
            # The cause stays out of the error, because it can quote what was sent.
            log.warning("hub_unavailable", exc_info=True)
            raise ToolUnavailable from None
        match result.content:
            case [TextContent(text=text)] if not result.is_error:
                if len(text.encode()) > MAX_RESULT:
                    raise ToolUnavailable
                return text
        raise ToolFailed


# --- What it says ---

WRAPPED = re.compile(
    r'[^\n]*\n<untrusted-data source="[a-z-]{1,32}"(?: truncated="true")?>\n'
    r"([^\n]*)\n</untrusted-data>"
)

type Id = Annotated[str, Field(pattern=r"^[0-9A-Za-z_-]{1,64}$")]


class _Hit(BaseModel):
    id: Id
    title: str | None
    url: str | None
    snippet: str


class _Hits(BaseModel):
    results: list[_Hit]


class _Whole(BaseModel):
    id: Id
    title: str | None
    url: str | None
    body: str | None
    occurred_at: AwareDatetime | None


class _Change(BaseModel):
    item_id: Id
    title: str | None
    change: Literal["created", "updated", "deleted"]
    at: AwareDatetime


class _Changes(BaseModel):
    changes: list[_Change]


def _read[T: BaseModel](shape: type[T], text: str) -> T:
    """Fields that aren't listed above are dropped. Anything else unexpected is refused."""
    found = WRAPPED.fullmatch(text)
    if found is None:
        raise ToolFailed
    try:
        return shape.model_validate_json(found[1], strict=True)
    except ValidationError:
        raise ToolFailed from None


def _site(address: str | None) -> str | None:
    """The site's name, if a link to the address is safe to show."""
    if not address or len(address) > MAX_ADDRESS or not address.isprintable() or " " in address:
        return None
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    if parts.scheme != "https" or "@" in parts.netloc:
        return None
    return parts.hostname


def _title(text: str | None) -> str:
    return " ".join(clean(text or "").split())[:MAX_TITLE]


def _cut(text: str) -> str:
    """Never in the middle of a word."""
    text = clean(text).strip()
    if len(text) <= MAX_TEXT:
        return text
    return text[:MAX_TEXT].rsplit(maxsplit=1)[0]


def _live(
    id: str, title: str | None, url: str | None, text: str | None, happened_at: datetime | None
) -> LiveItem | None:
    """None if it can't be quoted: there is no text, or nothing to link to."""
    site, text = _site(url), _cut(text or "")
    if not url or not site or not text:
        return None
    return LiveItem(id, _title(title) or site, url, text, datetime.now(UTC), happened_at)


def _whole_words(title: str | None, preview: str) -> str:
    """The title and the pieces of a preview, with a mark wherever something may be missing.

    The hub joins title and text, cuts out the best pieces, and marks the words it found like
    «this». It also cuts inside names and numbers: "pg_tool" can become "tool" and "10,000" "000".
    """
    name = " ".join(clean(title or "").split())
    pieces = re.sub("[«»]", "", clean(preview)).split(" … ")
    kept = [name]
    for number, piece in enumerate(pieces):
        rest = _after_title(name, piece) if number == 0 else None
        if rest is None:
            rest = piece.strip()
            if rest[:1].islower() or rest[:1].isdigit():
                rest = "".join(rest.split(maxsplit=1)[1:])
        if rest[-1:].isdigit():
            rest = "".join(rest.rsplit(maxsplit=1)[:-1])
        kept.append(rest)
    return f" {GAP} ".join(piece for piece in kept if piece)


def _after_title(title: str, piece: str) -> str | None:
    """What follows if the piece begins with the title or its end, or else None."""
    for start in range(len(title)):
        if start and (title[start - 1].isalnum() or title[start].isspace()):
            continue
        words = r"\s+".join(map(re.escape, title[start:].split()))
        if found := re.match(rf"\s*{words}(?!\w)", piece):
            return piece[found.end() :].strip()
    return None


def _any_word(query: str) -> str | None:
    """The same words as alternatives, or None if there is only one."""
    words = [word for word in re.findall(r"\w+", query) if word.casefold() not in ("or", "and")]
    while len(" or ".join(words)) > MAX_QUERY:
        words.pop()
    return " or ".join(words) if len(words) > 1 else None


# --- One question ---


@dataclass(frozen=True, slots=True)
class Change:
    id: str
    title: str
    kind: str
    at: datetime


class LiveItems:
    """What the hub gave for one question, and the tools that add to it."""

    def __init__(self, hub: Hub, named: set[str]) -> None:
        self._hub = hub
        self.named = named  # ids the hub told us. Only these may be opened
        self._found: dict[str, LiveItem] = {}
        self._opened: dict[str, LiveItem] = {}
        self.changes: list[Change] = []  # only to choose from: they have no address
        self.searches: list[tuple[str, int]] = []  # each with the number of items found
        self.is_down = False

    @property
    def runs(self) -> Mapping[str, Run]:
        return {HUB_SEARCH: self._search, OPEN_ITEM: self._open, HUB_CHANGES: self._list_changes}

    @property
    def best(self) -> list[LiveItem]:
        """Opened ones first, each once."""
        return list((self._opened | self._found | self._opened).values())

    async def _call(self, tool: str, arguments: dict[str, object]) -> str:
        if self.is_down:  # trying again would only use up the time
            raise ToolUnavailable
        try:
            return await self._hub.call(tool, arguments)
        except ToolUnavailable:
            self.is_down = True
            raise

    async def _search(self, words: Words) -> int:
        size, items = await self._find(words.query)
        # The hub looks for items with all the words, and models like to add "latest" or "news".
        if not items and (any_word := _any_word(words.query)):
            more, items = await self._find(any_word)
            size += more
        for item in items:
            self._found.setdefault(item.id, item)
            self.named.add(item.id)
        self.searches.append((words.query, len(items)))
        return size

    async def _find(self, query: str) -> tuple[int, list[LiveItem]]:
        text = await self._call("search_items", {"query": query, "limit": RESULTS})
        items = []
        for hit in _read(_Hits, text).results:
            preview = _whole_words(hit.title, hit.snippet)
            item = _live(hit.id, hit.title, hit.url, preview, None)
            if item:
                items.append(item)
        return len(text.encode()), items

    async def _open(self, wanted: Item) -> int:
        text = await self._call("get_item", {"id": wanted.id})
        whole = _read(_Whole, text)
        if whole.id != wanted.id:
            raise ToolFailed
        item = _live(whole.id, whole.title, whole.url, whole.body, whole.occurred_at)
        if item:
            self._opened[item.id] = item
        return len(text.encode())

    async def _list_changes(self, back: Days) -> int:
        since = datetime.now(UTC) - timedelta(days=back.days)
        text = await self._call("recent_changes", {"since": since.isoformat(), "limit": CHANGES})
        self.changes = [
            Change(change.item_id, _title(change.title) or "Untitled", change.change, change.at)
            for change in _read(_Changes, text).changes
            if change.change != "deleted"
        ]
        self.named |= {change.id for change in self.changes}
        return len(text.encode())
