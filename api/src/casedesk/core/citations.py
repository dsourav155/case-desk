"""Decides whether a sentence may be shown: each quote must really be in the source it names.

This proves that the quote is real and that the numbers match it. It doesn't prove that the
sentence says what the quote means.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from casedesk.core.evidence import GAP, Evidence, LiveItem

MAX_LINE = 4096  # bytes
MAX_SENTENCE = 300
SHORTEST_QUOTE, LONGEST_QUOTE = 20, 300

type Reason = Literal["too_long", "shape", "text", "source", "quote_length", "quote", "number"]


@dataclass(frozen=True, slots=True)
class Citation:
    source: Evidence
    start: int  # in the document, or in the live item's text
    end: int

    @property
    def text(self) -> str:
        """The source's own words, not the model's copy of them."""
        offset = self.source.start_offset
        return self.source.text[self.start - offset : self.end - offset]


@dataclass(frozen=True, slots=True)
class Sentence:
    text: str
    citations: tuple[Citation, ...]


@dataclass(frozen=True, slots=True)
class Rejected:
    reason: Reason


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Quote(_Strict):
    id: str
    q: str


class _Line(_Strict):
    c: Annotated[list[_Quote], Field(min_length=1, max_length=3)]
    s: str


class _Nothing(_Strict):
    none: Literal[True]


_WRITTEN: TypeAdapter[_Line | _Nothing] = TypeAdapter(_Line | _Nothing)


# gemma sometimes forgets the "]" on every line of an answer. After the end it may add a label, or
# commas and brackets, as if the lines were one long list.
FORGOTTEN_BRACKET = re.compile(r'"\}(?=\s*,\s*"s"\s*:)')
AFTER_THE_END = re.compile(r'(?<=")\}(?:\s*,\s*"id"\s*:\s*"S\d+"\s*\}|[\s,\]}]*)$')


def _mend(line: str) -> str:
    """Only the shape. The quote and the sentence are checked as strictly as any other."""
    return FORGOTTEN_BRACKET.sub('"}]', AFTER_THE_END.sub("}", line, count=1), count=1)


def _read(line: str) -> _Line | _Nothing | None:
    try:
        return _WRITTEN.validate_json(line)
    except ValidationError:
        return None


def check(line: str, evidence: Mapping[str, Evidence]) -> Sentence | Rejected | None:
    """One line of the model's answer. None if it says that the sources have no answer."""
    if len(line.encode(errors="replace")) > MAX_LINE:
        return Rejected("too_long")
    written = _read(line) or _read(_mend(line))
    if written is None:
        return Rejected("shape")
    if isinstance(written, _Nothing):
        return None

    text = _without_labels(_unescape(written.s), evidence)
    if not _is_plain(text):
        return Rejected("text")
    citations = []
    for cited in written.c:
        source = evidence.get(cited.id)
        if source is None:
            return Rejected("source")
        # The ends are stripped because models add or change marks there.
        quote = _fold(unicodedata.normalize("NFC", _unescape(cited.q)))[0].strip(EDGE_MARKS)
        if not SHORTEST_QUOTE <= len(quote) <= LONGEST_QUOTE:
            return Rejected("quote_length")
        place = _find(quote, source.text)
        if place is None:
            return Rejected("quote")
        start, end = place
        citation = Citation(source, source.start_offset + start, source.start_offset + end)
        if isinstance(source, LiveItem) and GAP in citation.text:
            return Rejected("quote")  # these words don't stand together in the original
        citations.append(citation)
    if not _proves_numbers(citations, text):
        return Rejected("number")
    return Sentence(text, tuple(citations))


# --- The sentence ---

LABEL = re.compile(r"\s*[\[(]\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*[\])]")
# An address, an email address, or marks that mean something in HTML or Markdown.
NOT_PLAIN = re.compile(r"://|www\.|[\w-]{2,}\.[a-z]{2,}|[@<>`]|\*\*|\]\(", re.IGNORECASE)
NUMBER = re.compile(r"\d+(?:[.,:/]\d+)*")
# "flight 214", but not the 14 in "AAR-14-01" or the year in "flight 214, 2013".
NAMED_NUMBER = re.compile(rf"([^\W\d_]+)\s+({NUMBER.pattern})")
THOUSANDS = re.compile(r",(?=\d{3}(?!\d))")


def _unescape(text: str) -> str:
    """Undoes what was done to the evidence, in case the model copied it as it saw it."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _without_labels(text: str, evidence: Mapping[str, Evidence]) -> str:
    """Models sometimes add the label to the sentence too: "It was wet (S2)."."""

    def remove(match: re.Match[str]) -> str:
        known = all(label in evidence for label in re.findall(r"S\d+", match[1]))
        return "" if known else match[0]

    return LABEL.sub(remove, text).strip()


def _is_plain(text: str) -> bool:
    return 0 < len(text) <= MAX_SENTENCE and text.isprintable() and not NOT_PLAIN.search(text)


def _numbers(text: str) -> set[str]:
    return {THOUSANDS.sub("", number) for number in NUMBER.findall(text)}


def _named_numbers(text: str) -> set[tuple[str, str]]:
    found = NAMED_NUMBER.findall(text)
    return {(word.casefold(), THOUSANDS.sub("", number)) for word, number in found}


def _proves_numbers(citations: Iterable[Citation], sentence: str) -> bool:
    """Every number must be in a quote, or in the quoted source's name after the same word.

    With "flight 214" in the name, "flight 214" is fine and "214 people" is not.
    """
    quoted: set[str] = set()
    named: set[tuple[str, str]] = set()
    for citation in citations:
        quoted |= _numbers(citation.text)
        named |= _named_numbers(citation.source.name)

    def remove(match: re.Match[str]) -> str:
        return " " if _named_numbers(match[0]) <= named else match[0]

    return _numbers(NAMED_NUMBER.sub(remove, sentence)) <= quoted


# --- The quote ---

DASHES = "-\u2010\u2011\u2012\u2013\u2212"
LONG_DASHES = "\u2014\u2015"
SAME = {dash: "-" for dash in DASHES}
SAME |= dict.fromkeys("‘’‚‛′`´", "'") | dict.fromkeys("“”„‟″«»", '"') | {"…": "..."}
SAME |= {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
EDGE_MARKS = " .,;:'\""
# A dash between two letters may be part of the word or only the end of a line. Either way it is
# left out on both sides, so "pres-<line break>sure", "pressure" and "pres-sure" are the same.
# A long dash, or one with spaces around it, stands between two words, as a space does.
PIECE = re.compile(
    rf"(?P<joint>(?<=[^\W\d_])[{DASHES}]\s*(?=[^\W\d_]))|(?P<space>(?:\s|[{LONG_DASHES}]|(?<=\s)[{DASHES}](?=\s))+)|.",
    re.DOTALL,
)


def _fold(text: str) -> tuple[str, list[int]]:
    """The text without differences that don't matter, and where each character came from."""
    folded: list[str] = []
    places: list[int] = []
    for piece in PIECE.finditer(text):
        if piece["joint"]:
            continue
        character = " " if piece["space"] else SAME.get(piece[0], piece[0].casefold())
        folded += character
        places += [piece.start()] * len(character)
    return "".join(folded), places


def _find(quote: str, text: str) -> tuple[int, int] | None:
    """Where the folded quote is in the text, if it is there without a word or number cut off."""
    folded, places = _fold(text)
    start = folded.find(quote)
    while start != -1:
        end = start + len(quote)
        if not _cuts_something(folded, start, end):
            return places[start], places[end - 1] + 1
        start = folded.find(quote, start + 1)
    return None


def _cuts_something(text: str, start: int, end: int) -> bool:
    """ "able" is in "unable", "fatal" in "non-fatal" and "10" in "10,000": all misleading."""
    first, last = text[start], text[end - 1]
    before, after = text[max(0, start - 2) : start], text[end : end + 2]
    if first.isalpha() and before[-1:].isalpha():
        return True
    if last.isalpha() and after[:1].isalpha():
        return True
    # A digit next to a letter is fine: footnote numbers are stuck to the word before them.
    if first.isdigit() and re.search(r"\w$|\d[.,:/]$|(^|\s)-$", before):
        return True
    return last.isdigit() and re.match(r"\w|[.,:/]\d", after) is not None
