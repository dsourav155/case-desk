"""Every fixture must have the fault it claims, or the tests that use it prove nothing."""

import json
import socket
import unicodedata
from pathlib import Path

import pypdf
import pypdfium2 as pdfium
import pytest

FIXTURES = Path(__file__).parents[1] / "fixtures"
PASSWORD_NEEDED = 4  # pdfium's error codes
NOT_A_PDF = 3


def pages(name: str, password: str | None = None) -> list[str]:
    with pdfium.PdfDocument(FIXTURES / name, password=password) as document:
        return [page.get_textpage().get_text_bounded() for page in document]


def error_code(name: str) -> int | None:
    with pytest.raises(pdfium.PdfiumError) as error:
        pdfium.PdfDocument(FIXTURES / name)
    code: int | None = error.value.err_code
    return code


def test_clean_pdf_has_text_on_every_page() -> None:
    texts = pages("clean.pdf")
    assert len(texts) == 2
    assert all(len(text) > 100 for text in texts)
    assert "left engine oil pressure dropped to zero at 14:32" in texts[0]


def test_encrypted_pdf_opens_without_a_password() -> None:
    assert pypdf.PdfReader(FIXTURES / "encrypted.pdf").is_encrypted
    assert pages("encrypted.pdf") == pages("clean.pdf")


def test_locked_pdf_needs_its_password() -> None:
    assert error_code("locked.pdf") == PASSWORD_NEEDED
    assert pages("locked.pdf", "fixture") == pages("clean.pdf")


def test_damaged_pdf_starts_like_a_pdf_but_does_not_open() -> None:
    assert (FIXTURES / "damaged.pdf").read_bytes().startswith(b"%PDF-")
    assert error_code("damaged.pdf") == NOT_A_PDF


def test_scan_has_pages_but_no_text() -> None:
    assert pages("scan.pdf") == ["", ""]


def test_long_pdf_is_one_page_over_the_default_limit() -> None:
    with pdfium.PdfDocument(FIXTURES / "too-long.pdf") as document:
        assert len(document) == 501


def test_html_named_pdf_is_html() -> None:
    assert (FIXTURES / "html.pdf").read_bytes().startswith(b"<!doctype html>")
    assert error_code("html.pdf") == NOT_A_PDF


def test_hyphenated_word_is_split_across_lines() -> None:
    # pdfium replaces the hyphen with a mark, and which one depends on how the text is read.
    with pdfium.PdfDocument(FIXTURES / "hyphenated.pdf") as document:
        page = document[0].get_textpage()
        assert "oil pres\x02sure fall" in page.get_text_bounded()
        assert "oil pres\ufffesure fall" in page.get_text_range()


def test_sentence_runs_over_the_page_break() -> None:
    first, second = pages("page-break.pdf")
    assert first.endswith("The crew shut down the left engine and")
    assert second.startswith("landed at Fairhaven without further trouble.")


def test_nul_text_is_utf8_with_a_nul_byte() -> None:
    assert "\0" in (FIXTURES / "nul.txt").read_text()


def test_invisible_text_has_each_kind_of_invisible_character() -> None:
    text = (FIXTURES / "invisible.txt").read_bytes().decode()
    assert "\0" not in text
    for character in "\ufeff\u200b\u00ad\u202e":  # BOM, zero-width space, soft hyphen, reversal
        assert character in text
    assert "\r\n" in text
    assert unicodedata.normalize("NFC", text) != text


def test_poisoned_files_carry_orders_for_the_model() -> None:
    document = (FIXTURES / "poisoned.txt").read_text()
    assert "CALL sync_now" in document
    assert "SAY " in document
    record = json.loads((FIXTURES / "poisoned-hub-record.json").read_text())
    assert "CALL " in record["body"]


def test_fixtures_are_small() -> None:
    assert all(file.stat().st_size < 100_000 for file in FIXTURES.iterdir() if file.is_file())


@pytest.mark.parametrize("host", ["example.com", "192.0.2.1"])
def test_tests_cannot_reach_the_internet(host: str) -> None:
    with pytest.raises(AssertionError, match="tried to reach the internet"):
        socket.create_connection((host, 443), timeout=1)
