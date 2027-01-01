"""The numbered sources a model may answer from."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from html import escape

MAX_SOURCES = 8
MAX_BYTES = 14_000  # about 3,500 tokens: 4 letters each in English, fewer in other scripts

GAP = "[…]"  # in a live item's text: something was left out here


@dataclass(frozen=True, slots=True)
class Source:
    passage_id: str
    document_id: str
    document_name: str
    page: int
    start_offset: int  # of the text, in the document
    text: str

    @property
    def name(self) -> str:
        return self.document_name


@dataclass(frozen=True, slots=True)
class LiveItem:
    """Something from outside, as it was when it was fetched."""

    id: str
    name: str
    url: str
    text: str
    fetched_at: datetime
    happened_at: datetime | None = None

    @property
    def start_offset(self) -> int:
        return 0  # it isn't part of anything longer


type Evidence = Source | LiveItem


def _block(label: str, source: Evidence) -> str:
    """Texts and names come from anyone, so neither may look like a mark of ours."""
    kind, date = "document", ""
    if isinstance(source, LiveItem):
        kind = "live"
        if source.happened_at:
            date = f' date="{source.happened_at:%Y-%m-%d}"'
    text = escape(source.text, quote=False)
    return f'<source id="{label}" {kind}="{escape(source.name)}"{date}>\n{text}\n</source>\n'


def label_sources[T: Evidence](sources: Iterable[T]) -> dict[str, T]:
    """The best that fit, as S1, S2 and so on. Best first.

    The model sees only these labels, so it can't name anything outside this one question.
    """
    labelled: dict[str, T] = {}
    room = MAX_BYTES
    for source in sources:
        if len(labelled) == MAX_SOURCES:
            break
        label = f"S{len(labelled) + 1}"
        size = len(_block(label, source).encode())
        if size <= room:  # if not, a shorter one further down may still fit
            labelled[label] = source
            room -= size
    return labelled


def as_text(evidence: Mapping[str, Evidence]) -> str:
    return "".join(_block(label, source) for label, source in evidence.items())
