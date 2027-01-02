"""Does the live app work? Looks at it as a visitor does, and needs no password.

Costs one question to the AI model. Everything else is free.
"""

import json
import re
import time
from collections.abc import Callable
from typing import Any

import httpx2

READY = "What caused the Colgan Air crash?"  # answered in advance
NOT_IN_THERE = "What was the pilot's favorite food?"  # this one too
# One of these is asked; all were tried before. A day's answers are saved, so the next run may
# need another.
NEW = (
    "How many people were on board the Asiana airplane?",
    "What type of helicopter crashed?",
    "Where was the Colgan Air flight going?",
    "At which airport did the Asiana airplane crash?",
    "Which company operated the helicopter?",
    "Was the helicopter pilot using night vision goggles?",
)
WAKING = 150  # seconds
AGAIN = 5


class Failed(Exception):
    """Says what is wrong."""


def _must(holds: object, otherwise: str) -> None:
    if not holds:
        raise Failed(otherwise)


class _Visit:
    def __init__(self, web: str, client: httpx2.Client, pause: Callable[[float], None]) -> None:
        self.web = web.rstrip("/")
        self.client = client
        self.pause = pause
        self.api = ""
        self.versions: dict[str, str] = {}
        self.token = ""
        self.sample = ""
        self.originals: set[str] = set()

    # --- Each step returns what there is to add, or raises Failed. ---

    def open_page(self) -> str:
        reply = self.client.get(self.web + "/")
        _must(reply.status_code == 200, f"status {reply.status_code}")
        self.versions["web app"] = reply.headers.get("x-version", "")
        # The page's own rules say which API it may talk to.
        policy = reply.headers.get("content-security-policy", "")
        found = re.search(r"connect-src 'self' (https?://[^\s;]+)", policy)
        if not found:
            raise Failed("the page doesn't say where its API is")
        self.api = found[1]
        return self.api

    def wake(self) -> str:
        started = time.monotonic()
        for _ in range(WAKING // AGAIN):
            try:
                reply = self.client.get(self.api + "/awake")
            except httpx2.TransportError:
                reply = None
            if reply is not None and reply.status_code == 200:
                self.versions["API"] = reply.headers.get("x-version", "")
                return ""
            if time.monotonic() - started > WAKING:
                break
            self.pause(AGAIN)
        raise Failed("no answer")

    def database(self) -> str:
        # It sleeps after five quiet minutes, sooner than the API. The first look wakes it.
        for _ in range(4):
            reply = self.client.get(self.api + "/ready")
            if reply.status_code == 200:
                return ""
            self.pause(AGAIN)
        raise Failed(f"status {reply.status_code}")

    def same_version(self) -> str:
        silent = [part for part, version in self.versions.items() if not version]
        _must(not silent, f"not told by: {', '.join(silent)}")
        said = ", ".join(f"{part} {version}" for part, version in self.versions.items())
        _must(len(set(self.versions.values())) == 1, said)
        return self.versions["API"]

    def sign_in(self) -> str:
        reply = self._auth("POST", "/sign-in/anonymous")
        _must(reply.status_code == 200, f"status {reply.status_code}")
        reply = self._auth("GET", "/token")
        _must(reply.status_code == 200, f"no token, status {reply.status_code}")
        self.token = reply.json()["token"]
        return ""

    def open_sample(self) -> str:
        found = [it for it in self._data("GET", "/v1/workspaces") if it["is_sample"]]
        _must(found, "it isn't there")
        self.sample = f"/v1/workspaces/{found[0]['id']}"
        documents = self._data("GET", f"{self.sample}/documents")["items"]
        _must(documents, "it has no documents")
        _must(all(it["status"] == "ready" for it in documents), "not every document is ready")
        self.originals = {it["source_url"] for it in documents if it["source_url"]}
        return f"{len(documents)} documents"

    def ready_answer(self) -> str:
        quotes, done = self._ask(READY)
        _must(done["cached"], "it was not saved in advance, so it cost something")
        return self._check(quotes, done)

    def not_in_there(self) -> str:
        _, done = self._ask(NOT_IN_THERE)
        _must(done["status"] == "not_found", f"it answered: {done['status']}")
        return ""

    def search(self) -> str:
        found = self._data("POST", f"{self.sample}/search", {"question": "stick shaker"})
        _must(found["passages"], "nothing was found")
        _must(not found["degraded"], "only by words: search by meaning didn't work")
        return ""

    def new_question(self) -> str:
        for question in NEW:
            try:
                quotes, done = self._ask(question)
            except Failed as busy:
                if "MODEL_BUSY" not in str(busy):
                    raise
                self.pause(15)
                quotes, done = self._ask(question)
            said = self._check(quotes, done)
            if not done["cached"]:
                return said
        return "all were asked already today, so the model was not tried"

    def open_originals(self) -> str:
        unsure = 0
        for address in sorted(self.originals):
            # Only the beginning: the files are large.
            with self.client.stream("GET", address, headers={"Range": "bytes=0-99"}) as reply:
                status = reply.status_code
            if status in (401, 403, 429) or status >= 500:
                unsure += 1
            else:
                _must(status in (200, 206), f"status {status} for {address}")
        return f"can't tell for {unsure}: the publisher didn't let us look" if unsure else ""

    def sign_out(self) -> str:
        reply = self._auth("POST", "/sign-out")
        _must(reply.status_code == 200, f"status {reply.status_code}")
        return ""

    # --- Helpers ---

    def _auth(self, method: str, path: str) -> httpx2.Response:
        body: object = {} if method == "POST" else None
        address = f"{self.web}/api/auth{path}"
        return self.client.request(method, address, headers={"Origin": self.web}, json=body)

    def _call(self, method: str, path: str, body: object = None) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {self.token}", "Origin": self.web}
        reply = self.client.request(
            method, self.api + path, headers=headers, json=body, follow_redirects=False
        )
        if reply.status_code != 200:
            try:
                code = reply.json()["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = ""
            raise Failed(f"status {reply.status_code} {code}".strip())
        return reply

    def _data(self, method: str, path: str, body: object = None) -> Any:
        return self._call(method, path, body).json()["data"]

    def _ask(self, question: str) -> tuple[list[Any], Any]:
        """The quotes of all sentences, and how it ended."""
        text = self._call("POST", f"{self.sample}/answers", {"question": question}).text
        quotes: list[Any] = []
        for name, data in re.findall(r"^event: (\w+)\r?\ndata: (.*)$", text, re.MULTILINE):
            if name == "sentence":
                quotes += json.loads(data)["citations"]
            elif name == "error":
                raise Failed(json.loads(data)["code"])
            elif name == "done":
                return quotes, json.loads(data)
        raise Failed("it broke off")

    def _check(self, quotes: list[Any], done: Any) -> str:
        """Every quote must stand in the document, exactly where the answer says."""
        _must(done["status"] == "answered", f"it ended as {done['status']}")
        _must(quotes, "no quotes")
        for quote in quotes:
            address = f"{self.sample}/documents/{quote['document_id']}/pages/{quote['page']}"
            page = self._data("GET", address)
            start = quote["start_offset"] - page["start_offset"]
            there = page["text"][start:][: len(quote["quote"])]
            # A quote may go on on the next page.
            _must(there and quote["quote"].startswith(there), "a quote isn't on the page it names")
        return f"{len(quotes)} quote{'' if len(quotes) == 1 else 's'} found on the page"


def run(web: str, client: httpx2.Client, *, pause: Callable[[float], None] = time.sleep) -> bool:
    """Prints a line for each step. True if all of them passed."""
    visit = _Visit(web, client, pause)
    # Without the first ones, nothing after them can be tried.
    steps: list[tuple[str, Callable[[], str], bool]] = [
        ("the web app opens", visit.open_page, True),
        ("the API wakes up", visit.wake, True),
        ("the database answers", visit.database, True),
        ("both run the same version", visit.same_version, False),
        ("a visitor can sign in", visit.sign_in, True),
        ("the sample case is there", visit.open_sample, True),
        ("a ready answer, with its source", visit.ready_answer, False),
        ("nothing is made up", visit.not_in_there, False),
        ("search by meaning and words", visit.search, False),
        ("a new question, with its source", visit.new_question, False),
        ("the original reports are still online", visit.open_originals, False),
        ("sign-out", visit.sign_out, False),
    ]
    passed = True
    for name, step, is_needed in steps:
        started = time.monotonic()
        try:
            more = step()
        except (Failed, httpx2.HTTPError, ValueError, KeyError, TypeError) as error:
            reason = str(error) if isinstance(error, Failed) else type(error).__name__
            print(f"FAILED  {name}: {reason}", flush=True)
            passed = False
            if is_needed:
                break
            continue
        took = f"{time.monotonic() - started:.1f} s"
        print(f"ok      {name} ({', '.join(filter(None, [more, took]))})", flush=True)
    return passed
