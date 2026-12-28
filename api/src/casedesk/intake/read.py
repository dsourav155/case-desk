"""Reads a file's text. Runs as a child process with limits, because the file may be hostile.

The file comes in on standard input. One JSON object goes out: {"mime", "pages"} or {"error"}.
"""

import json
import os
import re
import resource
import sys
import threading
import time
import unicodedata

import pypdfium2 as pdfium

MAX_CHARS = 3_000_000  # about four 300-page reports
MIN_CHARS_PER_PAGE = 100  # a scan often has a few stray words, such as a stamp
PASSWORD_NEEDED, UNKNOWN_PROTECTION = 4, 5  # pdfium's error codes

LINE_BREAK = re.compile("\r\n|[\r\v\f\u0085\u2028\u2029]")
HTML = re.compile(r"\s*<(!doctype html|html)\b", re.IGNORECASE)
# pdfium puts one of these where a line ended in a hyphen, depending on how the text is read.
SPLIT_WORD = re.compile("(\\w*)[\ufffe\x02](\\w*)")


class Refused(Exception):
    """Its only argument is an error code."""


def limit(memory_mb: int, seconds: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # no writing to files
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # a crash leaves no copy of the document
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 2**20, memory_mb * 2**20))
    else:
        # macOS ignores memory limits, so on a laptop the process watches itself instead.
        threading.Thread(target=_watch_memory, args=(memory_mb,), daemon=True).start()


def _watch_memory(memory_mb: int) -> None:
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < memory_mb * 2**20:
        time.sleep(0.01)
    os._exit(1)


def clean(text: str) -> str:
    """One kind of line break, no invisible characters, and one form for each accented letter."""
    text = LINE_BREAK.sub("\n", text)
    # Control, formatting, half and undefined characters.
    invisible = {
        ord(char): None
        for char in set(text) - {"\n", "\t"}
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Cn")
    }
    return unicodedata.normalize("NFC", text.translate(invisible))


def join_split_words(pages: list[str]) -> list[str]:
    """A word split at a line end is joined only if the document also has it whole.

    "pres-sure" becomes "pressure" if that word appears. Otherwise the hyphen stays, because it is
    usually part of the word: "low-speed", "EMB-110".
    """
    whole = {word for page in pages for word in re.findall(r"\w+", page.lower())}

    def join(split: re.Match[str]) -> str:
        first, second = split.groups()
        together = first + second
        return together if first and second and together.lower() in whole else f"{first}-{second}"

    return [SPLIT_WORD.sub(join, page) for page in pages]


def read_pdf(data: bytes, max_pages: int) -> list[str]:
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        locked = error.err_code in (PASSWORD_NEEDED, UNKNOWN_PROTECTION)
        raise Refused("ENCRYPTED_FILE" if locked else "DAMAGED_FILE") from None
    if len(document) > max_pages:
        raise Refused("TOO_MANY_PAGES")
    pages: list[str] = []
    chars = 0
    for page in document:
        # The other method, get_text_bounded, loses some spaces: "LOC9push-button".
        text_page = page.get_textpage()
        pages.append(text_page.get_text_range())
        text_page.close()
        page.close()
        chars += len(pages[-1])
        if chars > MAX_CHARS:
            raise Refused("PAYLOAD_TOO_LARGE")
    return pages


def read_file(data: bytes, max_pages: int) -> dict[str, object]:
    """The type comes from the content. The file's name is never asked for."""
    if b"%PDF-" in data[:1024]:
        pages = [clean(page) for page in join_split_words(read_pdf(data, max_pages))]
        if sum(map(len, pages)) < MIN_CHARS_PER_PAGE * len(pages) or not pages:
            raise Refused("NO_TEXT")
        return {"mime": "application/pdf", "pages": pages}
    try:
        text = data.decode()
    except UnicodeDecodeError:
        raise Refused("UNSUPPORTED_FILE") from None
    if "\0" in text or HTML.match(text):
        raise Refused("UNSUPPORTED_FILE")
    if len(text) > MAX_CHARS:
        raise Refused("PAYLOAD_TOO_LARGE")
    text = clean(text)
    if not text.strip():
        raise Refused("NO_TEXT")
    return {"mime": "text/plain", "pages": [text]}


def main() -> None:
    max_pages, memory_mb, seconds = map(int, sys.argv[1:])
    limit(memory_mb, seconds)
    result: dict[str, object]
    try:
        result = read_file(sys.stdin.buffer.read(), max_pages)
    except Refused as refused:
        result = {"error": refused.args[0]}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())


if __name__ == "__main__":
    main()
