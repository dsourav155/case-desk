"""Stands in for the integration hub, with replies recorded from a real one (made-up content).

It is as strict as the hub in what broke before: a goodbye labelled as JSON is refused, and one
key can only have so many sessions open.
"""

import gzip
import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import uuid4

RECORDED = Path(__file__).parent / "fixtures" / "hub"
KEY = "hub-key"
MAX_SESSIONS = 10
FILES = {"search_items": "search", "get_item": "item", "recent_changes": "changes"}


def recorded(name: str) -> str:
    return (RECORDED / f"{name}.txt").read_text()


def wrapped(value: object) -> str:
    """As the hub sends it."""
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    for mark in "<>&":
        text = text.replace(mark, f"\\u{ord(mark):04x}")
    return f'A notice.\n<untrusted-data source="items">\n{text}\n</untrusted-data>'


class Hub:
    def __init__(self) -> None:
        self.url = ""
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.received = ""  # every body, as it came
        self.requests = 0
        self.sessions: set[str] = set()
        self.replies = {tool: recorded(file) for tool, file in FILES.items()}
        self.items: dict[str, str] = {}  # replies to `get_item`, by id
        self.is_error = False
        self.delay = 0.0
        self.status = 200  # of every reply
        self.raw: bytes | None = None  # in place of the reply to a call
        self.is_packed = False
        self.drip = 0.0  # seconds between single bytes
        self.health = (200, "application/json; charset=utf-8", b'{"ok":true}')
        self.health_delay = 0.0
        self.woken: list[dict[str, str]] = []  # the headers of each time someone asked

    def result(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        text = self.items.get(arguments.get("id", ""), self.replies[tool])
        content = [{"type": "text", "text": text}]
        return {"content": content} | ({"isError": True} if self.is_error else {})


def _handler(hub: Hub) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status: int, body: bytes = b"", **headers: str) -> None:
            self.send_response(status)
            headers = {"content-type": "application/json", **headers}
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            if hub.drip:
                for byte in body:
                    time.sleep(hub.drip)
                    self.wfile.write(bytes([byte]))
            else:
                self.wfile.write(body)

        def refused(self) -> bool:
            hub.requests += 1
            if hub.status != 200:
                self.reply(hub.status, b"{}", location="https://elsewhere.example/mcp")
            elif self.headers["authorization"] != f"Bearer {KEY}":
                self.reply(401, b'{"ok":false}')
            else:
                return False
            return True

        def do_GET(self) -> None:
            if self.path != "/health":
                self.reply(405)
                return
            hub.woken.append({name.lower(): value for name, value in self.headers.items()})
            time.sleep(hub.health_delay)
            status, kind, body = hub.health
            headers = {"content-type": kind, "location": "https://elsewhere.example/"}
            self.reply(status, body, **headers)

        def do_DELETE(self) -> None:
            if self.refused():
                return
            if self.headers["content-type"]:
                self.reply(422)
                return
            hub.sessions.discard(self.headers["mcp-session-id"])
            self.reply(200)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["content-length"]))
            if self.refused():
                return
            hub.received += body.decode()
            message = json.loads(body)
            if message["method"] == "initialize":
                if len(hub.sessions) >= MAX_SESSIONS:
                    self.reply(429, b"{}")
                    return
                id = uuid4().hex
                hub.sessions.add(id)
                result = {
                    "protocolVersion": message["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "hub", "version": "1"},
                }
                self.done(message, result, mcp_session_id=id)
            elif "id" not in message:
                self.reply(202)
            else:
                params = message["params"]
                hub.calls.append((params["name"], params["arguments"]))
                time.sleep(hub.delay)
                if hub.raw is not None:
                    self.reply(200, hub.raw)
                else:
                    self.done(message, hub.result(params["name"], params["arguments"]))

        def done(self, message: Any, result: object, **headers: str) -> None:
            body = {"jsonrpc": "2.0", "id": message["id"], "result": result}
            data = json.dumps(body).encode()
            if hub.is_packed:
                data = gzip.compress(data)
                headers["content_encoding"] = "gzip"
            self.reply(200, data, **headers)

        def log_message(self, *_: object) -> None:
            pass

        def handle(self) -> None:
            try:
                super().handle()
            except ConnectionError:
                pass  # the client gave up waiting

    return Handler


@contextmanager
def running(port: int = 0) -> Iterator[Hub]:
    hub = Hub()
    with ThreadingHTTPServer(("127.0.0.1", port), _handler(hub)) as server:
        server.daemon_threads = True
        hub.url = f"http://127.0.0.1:{server.server_port}/mcp"
        Thread(target=server.serve_forever, args=(0.01,)).start()
        try:
            yield hub
        finally:
            server.shutdown()


if __name__ == "__main__":  # for the web app's browser tests
    with running(int(sys.argv[1])):
        Event().wait()
