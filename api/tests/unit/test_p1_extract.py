import asyncio
import json
import logging
import time
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest

from casedesk.intake import extract, read
from casedesk.intake.extract import Extractor, FileRefused

FIXTURES = Path(__file__).parents[1] / "fixtures"


async def refusal(extractor: Extractor, data: bytes) -> str:
    with pytest.raises(FileRefused) as refused:
        await extractor.extract(data)
    return refused.value.code


# Reading, in the real child process


async def test_pdf_gives_the_text_of_each_page() -> None:
    found = await Extractor().extract((FIXTURES / "clean.pdf").read_bytes())
    assert found.mime == "application/pdf"
    assert len(found.pages) == 2
    assert (
        found.pages[0].splitlines()[2] == "The left engine oil pressure dropped to zero at 14:32."
    )
    assert found.pages[1].startswith("Findings\n")


async def test_encrypted_pdf_that_opens_without_a_password_is_accepted() -> None:
    clean, encrypted = [
        await Extractor().extract((FIXTURES / name).read_bytes())
        for name in ("clean.pdf", "encrypted.pdf")
    ]
    assert encrypted == clean


async def test_text_file_is_one_clean_page() -> None:
    found = await Extractor().extract((FIXTURES / "invisible.txt").read_bytes())
    assert found.mime == "text/plain"
    assert found.pages == [
        "The oil pressure dropped to zero.\nThe caf\u00e9 at gate 4 was closed.\nInvoice fdp.exe\n"
    ]


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("locked.pdf", "ENCRYPTED_FILE"),
        ("damaged.pdf", "DAMAGED_FILE"),
        ("scan.pdf", "NO_TEXT"),
        ("too-long.pdf", "TOO_MANY_PAGES"),
        ("html.pdf", "UNSUPPORTED_FILE"),
        ("nul.txt", "UNSUPPORTED_FILE"),
    ],
)
async def test_each_bad_file_has_its_code(name: str, code: str) -> None:
    assert await refusal(Extractor(), (FIXTURES / name).read_bytes()) == code


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "NO_TEXT"),
        (b" \n\t\n", "NO_TEXT"),
        ("caf\u00e9".encode("latin-1"), "UNSUPPORTED_FILE"),
        (b"PK\x03\x04\x00\x00", "UNSUPPORTED_FILE"),
        (b"\n <HTML><p>Hello", "UNSUPPORTED_FILE"),
        (b"%PDF-1.7 and then nothing", "DAMAGED_FILE"),
        (b"a" * (read.MAX_CHARS + 1), "PAYLOAD_TOO_LARGE"),
    ],
)
async def test_other_bad_content_has_its_code(data: bytes, code: str) -> None:
    assert await refusal(Extractor(), data) == code


async def test_page_limit_can_be_changed() -> None:
    data = (FIXTURES / "clean.pdf").read_bytes()
    assert await refusal(Extractor(max_pages=1), data) == "TOO_MANY_PAGES"


# A hostile file, or a child that misbehaves


def memory_bomb() -> bytes:
    """A small PDF whose one page unpacks to 300 MB of drawing commands."""
    page = zlib.compress(b" " * 300_000_000, 9)
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R>>",
        b"<</Length %d/Filter/FlateDecode>>stream\n%b\nendstream" % (len(page), page),
    ]
    out, table = b"%PDF-1.4\n", b"0000000000 65535 f \n"
    for number, body in enumerate(objects, 1):
        table += b"%010d 00000 n \n" % len(out)
        out += b"%d 0 obj%bendobj\n" % (number, body)
    end = b"trailer<</Size 5/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)
    return out + b"xref\n0 5\n" + table + end


async def test_memory_bomb_is_stopped() -> None:
    bomb = memory_bomb()
    assert len(bomb) < 400_000
    # With room to unpack it, the page turns out to be empty. So the limit is what stops it below.
    assert await refusal(Extractor(memory_mb=4000), bomb) == "NO_TEXT"
    assert await refusal(Extractor(), bomb) == "DAMAGED_FILE"


type Pretend = Callable[[str], None]


@pytest.fixture
def pretend(monkeypatch: pytest.MonkeyPatch) -> Pretend:
    """Runs this code as the child process instead of the reader."""
    return lambda code: monkeypatch.setattr(extract, "CHILD", ("-c", code))


async def test_endless_child_is_stopped_while_other_work_goes_on(
    pretend: Pretend, caplog: pytest.LogCaptureFixture
) -> None:
    pretend("while True: pass")
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    other_work = asyncio.create_task(tick())
    start = time.monotonic()
    assert await refusal(Extractor(seconds=1), b"text") == "DAMAGED_FILE"
    other_work.cancel()
    assert 0.9 < time.monotonic() - start < 3
    assert ticks > 30
    assert [(r.message, getattr(r, "code", "")) for r in caplog.records] == [
        ("extraction_stopped", "timeout")
    ]


@pytest.mark.parametrize(
    "code",
    [
        "import os; os.abort()",
        "raise SystemExit(1)",
        "print('not json')",
        """print('{"mime": "text/html", "pages": ["a"]}')""",
        """print('{"mime": "text/plain", "pages": [1]}')""",
    ],
)
async def test_child_that_dies_or_talks_nonsense_is_a_damaged_file(
    pretend: Pretend, caplog: pytest.LogCaptureFixture, code: str
) -> None:
    caplog.set_level(logging.WARNING)
    pretend(code)
    assert await refusal(Extractor(seconds=20), b"text " * 100_000) == "DAMAGED_FILE"
    assert len(caplog.records) == 1


async def test_endless_output_is_cut_off_long_before_the_time_limit(pretend: Pretend) -> None:
    pretend("import sys; sys.stdin.read()\nwhile True: print('x' * 10**6)")
    start = time.monotonic()
    assert await refusal(Extractor(seconds=20), b"text") == "DAMAGED_FILE"
    assert time.monotonic() - start < 10


async def test_child_gets_no_secrets(pretend: Pretend, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "secret")
    monkeypatch.setenv("CASE_LLM_API_KEY", "secret")
    pretend(
        "import json, os, sys\n"
        "seen = str(dict(os.environ)) + str(sys.argv)\n"
        "print(json.dumps({'mime': 'text/plain', 'pages': [seen]}))"
    )
    found = await Extractor().extract(b"text")
    assert "secret" not in found.pages[0]


async def test_one_file_at_a_time(pretend: Pretend) -> None:
    pretend(
        "import json, time\n"
        "start = time.time(); time.sleep(0.3)\n"
        "print(json.dumps({'mime': 'text/plain', 'pages': [str(start), str(time.time())]}))"
    )
    extractor = Extractor()
    runs = await asyncio.gather(*(extractor.extract(b"text") for _ in range(3)))
    times = sorted([float(moment) for moment in run.pages] for run in runs)
    assert times[0][1] <= times[1][0] <= times[1][1] <= times[2][0]


async def test_child_is_stopped_when_the_request_goes_away(
    pretend: Pretend, tmp_path: Path
) -> None:
    alive = tmp_path / "alive"
    pretend(
        "import pathlib, time\n"
        f"while True: pathlib.Path({json.dumps(str(alive))}).write_text(str(time.time()))"
    )
    extractor = Extractor()
    request = asyncio.create_task(extractor.extract(b"text"))
    while not alive.exists():  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    before = alive.read_text()
    await asyncio.sleep(0.1)
    assert alive.read_text() == before


# Cleaning


@pytest.mark.parametrize("mark", ["\ufffe", "\x02"])
def test_word_split_at_a_line_end_is_joined_if_the_document_uses_it_whole(mark: str) -> None:
    pages = [f"the oil pres{mark}sure fell at low{mark}speed", "Pressure was zero."]
    assert read.join_split_words(pages) == [
        "the oil pressure fell at low-speed",
        "Pressure was zero.",
    ]


@pytest.mark.parametrize(
    ("split", "joined"),
    [
        ("EMB\ufffe110", "EMB-110"),
        ("Rolls\ufffeRoyce", "Rolls-Royce"),
        ("approach\ufffeto-stall", "approach-to-stall"),
        ("99\ufffe01", "99-01"),
        ("end \ufffe start", "end - start"),
    ],
)
def test_other_split_words_keep_the_hyphen_that_was_printed(split: str, joined: str) -> None:
    assert read.join_split_words([split]) == [joined]


def test_split_word_in_a_real_pdf() -> None:
    pages = read.read_pdf((FIXTURES / "hyphenated.pdf").read_bytes(), max_pages=5)
    assert read.join_split_words(pages) == [
        "The crew saw the oil pres-sure fall and shut down the engine."
    ]
    assert read.join_split_words([*pages, "pressure"])[0] == (
        "The crew saw the oil pressure fall and shut down the engine."
    )


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("a\r\nb\rc\u2028d\u0085e\x0cf", "a\nb\nc\nd\ne\nf"),
        ("a\tb", "a\tb"),
        ("a\0b\x1bc\x7f", "abc"),
        ("\u200b\u2060\ufeff\u202e\u2066a\u00ad", "a"),
        ("a\U000e0041\U000e0042b", "ab"),  # letters that people can't see but a model can read
        ("a\ud800b\uffff", "ab"),
        ("e\u200b\u0301", "\u00e9"),
        ("\u65e5\u672c \U0001f642 \u201cquoted\u201d \u2013 5\u00a0\u00b0C", None),
    ],
)
def test_cleaning(text: str, cleaned: str | None) -> None:
    assert read.clean(text) == (text if cleaned is None else cleaned)
    assert read.clean(read.clean(text)) == read.clean(text)
