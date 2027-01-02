"""Takes in one file: read, check, save its text, forget the file."""

import hashlib
import re
from collections.abc import AsyncIterable
from typing import Annotated

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from pydantic import AfterValidator, AnyUrl, BaseModel, ConfigDict, TypeAdapter, UrlConstraints

from casedesk.core.ids import new_id
from casedesk.db.audit import add_audit
from casedesk.db.repo import Document, NewDocument, Page, for_workspace
from casedesk.db.retention import delete_expired_documents
from casedesk.db.workspaces import count_all_characters, is_sample
from casedesk.intake.extract import Extractor, FileRefused
from casedesk.intake.read import clean

MAX_ADDRESS = 2000
# Characters of text. In the database each takes about 40 bytes, most of them for searching, and
# the free one holds 1 GB. Samples don't count: only the command line fills them.
CASE_ROOM = 1_250_000  # about 500 pages
APP_ROOM = 5_000_000  # all cases together

_HTTPS = TypeAdapter[AnyUrl](
    Annotated[AnyUrl, UrlConstraints(allowed_schemes=["https"], host_required=True)],
    config=ConfigDict(hide_input_in_errors=True),
)


def _name(given: str) -> str:
    """For display only, never used as a path."""
    last_part = re.split(r"[/\\]", given)[-1]
    return " ".join(clean(last_part).split())[:200].rstrip() or "Untitled"


def _address(given: str) -> str:
    url = _HTTPS.validate_python(given)
    if url.username is not None or url.password is not None:
        raise ValueError("must not contain a user name or password")
    # Links to a page of the original get their own fragment.
    address = str(url).partition("#")[0]
    if len(address) > MAX_ADDRESS:
        raise ValueError(f"must have at most {MAX_ADDRESS} characters")
    return address


class FileInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: Annotated[str, AfterValidator(_name)]
    # Where the original is published. Only shown as a link; this app never opens it.
    source_url: Annotated[str, AfterValidator(_address)] | None = None


class Uploader:
    def __init__(
        self,
        pool: AsyncConnectionPool[AsyncConnection],
        extractor: Extractor,
        *,
        max_bytes: int,
        case_room: int = CASE_ROOM,
        app_room: int = APP_ROOM,
    ) -> None:
        self._pool = pool
        self._extractor = extractor
        self._max_bytes = max_bytes
        self._case_room = case_room
        self._app_room = app_room

    async def add(
        self,
        workspace_id: str,
        user_id: str,
        info: FileInfo,
        chunks: AsyncIterable[bytes],
        *,
        request_id: str = "cli",
    ) -> tuple[Document, bool]:
        """The document, and whether it is new. Raises FileRefused if it can't be used."""
        data, sha256 = await self._read(chunks)
        async with self._pool.connection() as connection:
            if existing := await for_workspace(connection, workspace_id).find_document(sha256):
                return existing, False

        extracted = await self._extractor.extract(data)
        # The document's text is its pages joined by one line break.
        pages: list[Page] = []
        start = 0
        for number, text in enumerate(extracted.pages, 1):
            pages.append(Page(number, start, text))
            start += len(text) + 1
        document = NewDocument(
            id=new_id(),
            name=info.name,
            source_url=info.source_url,
            sha256=sha256,
            mime=extracted.mime,
            char_count=start - 1,
            uploaded_by=user_id,
        )

        async with self._pool.connection() as connection:
            repo = for_workspace(connection, workspace_id)
            while True:
                async with connection.transaction():
                    is_new = await repo.add_document(document, pages)
                    if is_new:
                        await self._check_room(connection, workspace_id)
                        await add_audit(
                            connection,
                            workspace_id,
                            user_id,
                            "upload",
                            document.id,
                            "done",
                            request_id,
                        )
                # Not new: the same file was saved while this one was being read.
                if saved := await repo.find_document(sha256):
                    return saved, is_new
                # An expired copy of the file is in the way, or was until just now.
                await delete_expired_documents(connection, request_id)

    async def _check_room(self, connection: AsyncConnection, workspace_id: str) -> None:
        """Called with the document already in. Refusing it takes it out again."""
        if await is_sample(connection, workspace_id):
            return
        if await for_workspace(connection, workspace_id).count_characters() > self._case_room:
            raise FileRefused(
                "PAYLOAD_TOO_LARGE",
                "This case has no room for it. A case holds about 500 pages."
                " Delete a document, or choose a shorter one.",
            )
        if await count_all_characters(connection) > self._app_room:
            raise FileRefused(
                "PAYLOAD_TOO_LARGE",
                "This free app has no room for it right now. Try a shorter one, or come back"
                " another day.",
            )

    async def _read(self, chunks: AsyncIterable[bytes]) -> tuple[bytes, bytes]:
        """The file and its hash. Stops as soon as it is too large."""
        data, digest = bytearray(), hashlib.sha256()
        async for chunk in chunks:
            data += chunk
            if len(data) > self._max_bytes:
                raise FileRefused("PAYLOAD_TOO_LARGE")
            digest.update(chunk)
        return bytes(data), digest.digest()
