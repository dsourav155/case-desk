"""Shows a person the worst results and notes why each went wrong.

The person decides what only a reader can: whether another passage answers the question too, and
whether the answer was cut badly. The rest follows from the ranks.
"""

import csv
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import inf
from pathlib import Path

from casedesk.core.metrics import Place, covers
from casedesk.evals.compare import Search, Vectors, found, measure
from casedesk.evals.gold import Question
from casedesk.evals.label import Desk, Source

ABOVE = 3  # passages to read from those ranked before the answer
HEADER = ["id", "words", "meaning", "both", "cause"]


@dataclass(frozen=True, slots=True)
class Miss:
    question: Question
    words: int | None  # the rank of the answer in each list
    meaning: int | None
    both: int | None
    marked: list[Place]
    answer: Place | None  # the passage with the answer; None if splitting left none
    above: list[Place]


def _late(rank: int | None) -> float:
    return inf if rank is None else rank


def worst(questions: Sequence[Question], vectors: Vectors, count: int) -> list[Miss]:
    """Tuning questions whose answer wasn't first in the merged list, worst first."""
    searches: tuple[Search, ...] = ("words", "meaning", "both")
    misses = []
    for results in zip(*(measure(questions, vectors, "tune", s) for s in searches), strict=True):
        question, both = results[-1].question, results[-1].ranks
        if results[-1].ndcg == 1:
            continue
        part = max(range(len(both)), key=lambda number: _late(both[number]))
        marked = [Place(s.document_sha, s.start, s.end) for s in question.parts[part]]
        listed = [vectors.places[number] for number in found(vectors, question.question, "both")]
        rank = both[part]
        candidates = listed[rank - 1 :] if rank else vectors.places
        answer = next((p for p in candidates if any(covers(p, place) for place in marked)), None)
        above = listed[: min(ABOVE, rank - 1 if rank else ABOVE)]
        ranks = [result.ranks[part] for result in results]
        misses.append(Miss(question, ranks[0], ranks[1], rank, marked, answer, above))
    return sorted(misses, key=lambda miss: (-_late(miss.both), miss.question.id))[:count]


def from_ranks(words: int | None, meaning: int | None, both: int | None) -> str:
    if min(_late(words), _late(meaning)) < _late(both):
        return "merging"
    return "words" if _late(words) > _late(meaning) else "meaning"


class Sorter(Desk):
    def __init__(
        self,
        sources: Sequence[Source],
        misses: Sequence[Miss],
        file: Path,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        super().__init__(sources, file, ask=ask, say=say)
        self._misses = misses

    def _one_question(self) -> bool:
        rows = self._rows()
        done = {row[0] for row in rows}
        left = [miss for miss in self._misses if miss.question.id not in done]
        if not left:
            self._say("All done. Causes:")
            for cause, times in Counter(row[-1] for row in rows).most_common():
                self._say(f"  {cause}: {times}")
            return False
        miss = left[0]
        self._say(f"\n{'=' * 70}\nLeft: {len(left)}\n\n{miss.question.question}")
        cause = self._cause(miss)
        ranks = [str(rank or "-") for rank in (miss.words, miss.meaning, miss.both)]
        self._file.parent.mkdir(parents=True, exist_ok=True)
        with self._file.open("a", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            if not rows:
                writer.writerow(HEADER)
            writer.writerow([miss.question.id, *ranks, cause])
        return True

    def _rows(self) -> list[list[str]]:
        if not self._file.exists():
            return []
        with self._file.open(encoding="utf-8", newline="") as saved:
            return list(csv.reader(saved))[1:]

    def _cause(self, miss: Miss) -> str:
        if miss.answer is None:
            self._say("\nNo passage holds half of the answer.")
            return "splitting"
        self._passage("THE MARKED ANSWER is between [[ and ]]", miss.answer, miss.marked)
        for number, place in enumerate(miss.above, 1):
            self._passage(f"SEARCH PUT THIS HIGHER, number {number}", place, [])
        self._say(f"\n{miss.question.question}")
        if (
            self._choice("\n1. Does a passage that was put higher answer it too? (y/n): ", "yn")
            == "y"
        ):
            return "wrong label"
        if (
            self._choice("2. Is the marked answer cut off by its passage's edge? (y/n): ", "yn")
            == "y"
        ):
            return "splitting"
        return from_ranks(miss.words, miss.meaning, miss.both)

    def _passage(self, title: str, place: Place, marked: Sequence[Place]) -> None:
        source = next(source for source in self._sources if source.sha256 == place.document)
        page = bisect_right([page.start_offset for page in source.pages], place.start)
        text = source.text[place.start : place.end]
        span = next((span for span in marked if covers(place, span)), None)
        if span:
            first, last = max(0, span.start - place.start), span.end - place.start
            text = f"{text[:first]}[[{text[first:last]}]]{text[last:]}"
        self._say(f"\n--- {title} ({source.name}, page {page}) ---\n{text}")
