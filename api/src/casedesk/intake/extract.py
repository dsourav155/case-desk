"""Gets the text out of an uploaded file, in a child process that can be stopped."""

import asyncio
import logging
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from casedesk.intake.read import MAX_CHARS

log = logging.getLogger(__name__)

CHILD = ("-m", "casedesk.intake.read")
MAX_OUTPUT = 4 * MAX_CHARS + 100_000  # a character is at most 4 bytes

type Code = Literal[
    "UNSUPPORTED_FILE",
    "ENCRYPTED_FILE",
    "DAMAGED_FILE",
    "NO_TEXT",
    "TOO_MANY_PAGES",
    "PAYLOAD_TOO_LARGE",
]


class FileRefused(Exception):
    def __init__(self, code: Code, message: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.message = message  # None: what the code always says


class Extracted(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    mime: Literal["application/pdf", "text/plain"]
    pages: list[str]


class _Refusal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    error: Code


class _Reply(BaseModel):
    reply: Extracted | _Refusal


class Extractor:
    """Make one and share it: it reads one file at a time, so memory use stays known."""

    def __init__(self, *, max_pages: int = 500, seconds: int = 60, memory_mb: int = 256) -> None:
        self._limits = (max_pages, memory_mb, seconds)
        self._seconds = seconds
        self._one_at_a_time = asyncio.Lock()

    async def extract(self, data: bytes) -> Extracted:
        """Raises FileRefused if the file can't be read, for whatever reason."""
        async with self._one_at_a_time:
            try:
                async with asyncio.timeout(self._seconds):
                    output = await self._run(data)
            except TimeoutError:
                log.warning("extraction_stopped", extra={"code": "timeout"})
                raise FileRefused("DAMAGED_FILE") from None
        try:
            # The child read a hostile file, so its answer is checked like any other input.
            reply = _Reply.model_validate_json(b'{"reply":' + output + b"}").reply
        except ValidationError:
            log.warning("extraction_stopped", extra={"code": "crashed"})
            raise FileRefused("DAMAGED_FILE") from None
        if isinstance(reply, _Refusal):
            raise FileRefused(reply.error)
        return reply

    async def _run(self, data: bytes) -> bytes:
        """The child's output, or nothing if it said too much."""
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            *CHILD,
            *map(str, self._limits),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,  # an error message may quote the document
            env={},  # no secrets
        )
        assert process.stdin and process.stdout  # noqa: S101
        try:
            try:
                process.stdin.write(data)
                await process.stdin.drain()
                process.stdin.close()
            except ConnectionError:
                pass  # it stopped before reading everything; its output says why
            try:
                await process.stdout.readexactly(MAX_OUTPUT + 1)
            except asyncio.IncompleteReadError as finished:
                return finished.partial
            return b""
        finally:
            if process.returncode is None:
                process.kill()
            # wait() only returns once the output has been read to its end.
            while await process.stdout.read(2**16):
                pass
            await process.wait()
