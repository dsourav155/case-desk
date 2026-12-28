import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import psycopg
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.db.pool import open_pool
from casedesk.db.repo import Repo, for_workspace
from casedesk.intake.extract import Extractor, FileRefused
from casedesk.intake.upload import FileInfo, Uploader

FIXTURES = Path(__file__).parents[1] / "fixtures"
CLEAN = (FIXTURES / "clean.pdf").read_bytes()
INFO = FileInfo(name="report.pdf", source_url="https://example.com/report.pdf")

type Pool = AsyncConnectionPool[AsyncConnection]


@pytest.fixture
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as db:
            await db.execute("INSERT INTO app.workspaces (id, name) VALUES ('w', 'W'), ('v', 'V')")
        yield pool
        async with pool.connection() as db:
            await db.execute("DELETE FROM app.workspaces WHERE id IN ('w', 'v')")


@pytest.fixture
def uploader(pool: Pool) -> Uploader:
    return Uploader(pool, Extractor(), max_bytes=1_000_000)


async def stream(data: bytes, size: int = 1000) -> AsyncIterator[bytes]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def rows(pool: Pool) -> tuple[int, int]:
    async with pool.connection() as db:
        found = await db.execute(
            "SELECT (SELECT count(*) FROM app.documents), (SELECT count(*) FROM app.pages)"
        )
        row = await found.fetchone()
    assert row
    return row[0], row[1]


async def test_upload_saves_the_document_and_its_pages(pool: Pool, uploader: Uploader) -> None:
    document, is_new = await uploader.add("w", "u", INFO, stream(CLEAN))
    assert is_new
    assert (document.name, document.status) == ("report.pdf", "processing")
    assert (document.mime, document.page_count) == ("application/pdf", 2)
    assert document.source_url == "https://example.com/report.pdf"
    async with pool.connection() as db:
        repo = for_workspace(db, "w")
        assert await repo.find_document(hashlib.sha256(CLEAN).digest()) == document
        pages = [await repo.get_page(document.id, number) for number in (1, 2)]
    text = "\n".join(page.text for page in pages if page)
    assert len(text) == document.char_count
    for page in pages:
        assert page
        assert text[page.start_offset :].startswith(page.text)
        assert len(page.text) > 100
    assert pages[1]
    assert text[pages[1].start_offset - 1] == "\n"


async def test_same_file_again_gives_the_first_document(pool: Pool, uploader: Uploader) -> None:
    first, _ = await uploader.add("w", "u", INFO, stream(CLEAN))
    again, is_new = await uploader.add("w", "u2", FileInfo(name="other name"), stream(CLEAN, 7))
    assert (again, is_new) == (first, False)
    assert await rows(pool) == (1, 2)


async def test_known_file_is_not_opened_again(
    uploader: Uploader, monkeypatch: pytest.MonkeyPatch
) -> None:
    await uploader.add("w", "u", INFO, stream(CLEAN))

    async def fail(self: Extractor, data: bytes) -> None:
        pytest.fail("opened a file it already had")

    monkeypatch.setattr(Extractor, "extract", fail)
    assert not (await uploader.add("w", "u", INFO, stream(CLEAN)))[1]


async def test_same_file_in_another_workspace_is_a_new_document(uploader: Uploader) -> None:
    first, _ = await uploader.add("w", "u", INFO, stream(CLEAN))
    other, is_new = await uploader.add("v", "u", INFO, stream(CLEAN))
    assert is_new
    assert other.id != first.id


async def test_same_file_sent_at_the_same_moment_is_saved_once(
    pool: Pool, uploader: Uploader
) -> None:
    results = await asyncio.gather(*(uploader.add("w", "u", INFO, stream(CLEAN)) for _ in range(4)))
    assert len({document.id for document, _ in results}) == 1
    assert sorted(is_new for _, is_new in results) == [False, False, False, True]
    assert await rows(pool) == (1, 2)


async def test_reading_stops_at_the_size_limit(pool: Pool) -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        while True:
            sent += 1000
            yield b"a" * 1000

    with pytest.raises(FileRefused, match="PAYLOAD_TOO_LARGE"):
        await Uploader(pool, Extractor(), max_bytes=10_000).add("w", "u", INFO, endless())
    assert sent == 11_000
    assert await rows(pool) == (0, 0)


async def test_file_of_exactly_the_limit_is_accepted(pool: Pool) -> None:
    uploader = Uploader(pool, Extractor(), max_bytes=len(CLEAN))
    assert (await uploader.add("w", "u", INFO, stream(CLEAN)))[1]


@pytest.mark.parametrize("name", ["damaged.pdf", "locked.pdf", "scan.pdf", "html.pdf", "nul.txt"])
async def test_refused_file_leaves_nothing(pool: Pool, uploader: Uploader, name: str) -> None:
    with pytest.raises(FileRefused):
        await uploader.add("w", "u", INFO, stream((FIXTURES / name).read_bytes()))
    assert await rows(pool) == (0, 0)


async def test_upload_that_breaks_off_leaves_nothing(pool: Pool, uploader: Uploader) -> None:
    async def broken() -> AsyncIterator[bytes]:
        yield CLEAN[:500]
        raise ConnectionResetError

    with pytest.raises(ConnectionResetError):
        await uploader.add("w", "u", INFO, broken())
    assert await rows(pool) == (0, 0)


async def test_database_failure_halfway_leaves_nothing(
    pool: Pool, uploader: Uploader, connect: Callable[[str], psycopg.Connection]
) -> None:
    owner = connect("migrator")
    owner.execute("ALTER TABLE app.pages ADD CONSTRAINT one_page CHECK (number < 2)")
    try:
        with pytest.raises(psycopg.errors.CheckViolation):
            await uploader.add("w", "u", INFO, stream(CLEAN))
    finally:
        owner.execute("ALTER TABLE app.pages DROP CONSTRAINT one_page")
    assert await rows(pool) == (0, 0)


async def test_no_connection_is_held_while_a_file_is_read(
    pool: Pool, uploader: Uploader, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise a few slow files would stop everyone else from using the database."""
    used: list[int] = []
    extract = Extractor.extract

    async def spy(self: Extractor, data: bytes) -> object:
        stats = pool.get_stats()
        used.append(stats["pool_size"] - stats["pool_available"])
        return await extract(self, data)

    monkeypatch.setattr(Extractor, "extract", spy)
    await uploader.add("w", "u", INFO, stream(CLEAN))
    assert used == [0]


async def test_deleted_between_the_check_and_the_save(
    pool: Pool, uploader: Uploader, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The save finds a twin, but the twin is gone when it is looked up: save again."""
    add, tries = Repo.add_document, 0

    async def twin_first(self: Repo, *args: object) -> bool:
        nonlocal tries
        tries += 1
        return False if tries == 1 else await add(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(Repo, "add_document", twin_first)
    assert (await uploader.add("w", "u", INFO, stream(CLEAN)))[1]
