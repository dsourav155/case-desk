import time

import pytest
from pydantic import ValidationError

from casedesk.core.ids import new_id
from casedesk.intake.upload import FileInfo


def test_ids_are_unique_and_sort_by_time() -> None:
    ids = [new_id() for _ in range(1000)]
    assert len(set(ids)) == 1000
    assert all(len(id) == 26 and set(id) <= set("0123456789ABCDEFGHJKMNPQRSTVWXYZ") for id in ids)
    time.sleep(0.002)
    assert new_id() > max(ids)
    # The first ten characters are the time: this is the example in the ULID specification.
    assert new_id(milliseconds=1469918176385)[:10] == "01ARYZ6S41"


@pytest.mark.parametrize(
    ("given", "shown"),
    [
        ("report.pdf", "report.pdf"),
        ("  Report\t of\n2020 .pdf ", "Report of 2020 .pdf"),
        ("C:\\fakepath\\report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("invoice\u202efdp.exe", "invoicefdp.exe"),  # a mark that reverses the text after it
        ("\0\u200b", "Untitled"),
        ("", "Untitled"),
        ("folder/", "Untitled"),
        ("a" * 300 + ".pdf", "a" * 200),
        ("<b>caf\u00e9</b>.pdf", "b>.pdf"),
    ],
)
def test_name_is_cleaned(given: str, shown: str) -> None:
    assert FileInfo(name=given).name == shown


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        (None, None),
        ("https://example.com/a.pdf", "https://example.com/a.pdf"),
        ("https://example.com/a.pdf?x=1&y=2", "https://example.com/a.pdf?x=1&y=2"),
        # The link gets its own #page=N later.
        ("https://example.com/a.pdf#page=3", "https://example.com/a.pdf"),
        ("https://ex\u0430mple.com/", "https://xn--exmple-4nf.com/"),  # a look-alike Cyrillic a
    ],
)
def test_good_address(given: str | None, kept: str | None) -> None:
    assert FileInfo(name="a", source_url=given).source_url == kept


@pytest.mark.parametrize(
    "address",
    [
        "",
        "http://example.com/a.pdf",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "//example.com/a.pdf",
        "example.com/a.pdf",
        "https://",
        "https://user@example.com/",
        "https://user:secret@example.com/",
        "https://example.com@evil.example/",
        "https://example.com/" + "a" * 2000,
        "https://example.com/" + "\u00e9" * 700,  # too long once encoded
    ],
)
def test_bad_address_is_refused_without_repeating_it(address: str) -> None:
    with pytest.raises(ValidationError) as error:
        FileInfo(name="a", source_url=address)
    assert "example" not in str(error.value)
