"""The numbered sources a model may answer from."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html import escape

MAX_SOURCES = 8
MAX_BYTES = 14_000  # about 3,500 tokens: 4 letters each in English, fewer in other scripts


@dataclass(frozen=True, slots=True)
class Source:
    passage_id: str
    document_id: str
    document_name: str
    page: int
    start_offset: int  # of the text, in the document
    text: str


def _block(label: str, source: Source) -> str:
    """Documents and their names come from anyone, so neither may look like a mark of ours."""
    name = escape(source.document_name)
    return (
        f'<source id="{label}" document="{name}">\n{escape(source.text, quote=False)}\n</source>\n'
    )


def label_sources(sources: Iterable[Source]) -> dict[str, Source]:
    """The best that fit, as S1, S2 and so on. Best first.

    The model sees only these labels, so it can't name anything outside this one question.
    """
    labelled: dict[str, Source] = {}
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


def as_text(evidence: Mapping[str, Source]) -> str:
    return "".join(_block(label, source) for label, source in evidence.items())
