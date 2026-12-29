"""How good a list of search results is. Pure sums, no libraries.

An answer has parts that are all needed; a part has places, any one of which is enough.
First find the rank of each part with `part_ranks`, then score the ranks.
"""

import random
from collections.abc import Sequence
from math import log2
from typing import NamedTuple


class Place(NamedTuple):
    document: str
    start: int
    end: int


def covers(result: Place, place: Place) -> bool:
    """Whether the result holds at least half of the place."""
    shared = min(result.end, place.end) - max(result.start, place.start)
    return result.document == place.document and 2 * shared >= place.end - place.start


def part_ranks(parts: Sequence[Sequence[Place]], results: Sequence[Place]) -> list[int | None]:
    """For each part, the rank (from 1) of the first result with one of its places."""
    return [
        next(
            (
                rank
                for rank, result in enumerate(results, 1)
                if any(covers(result, place) for place in part)
            ),
            None,
        )
        for part in parts
    ]


def recall(ranks: Sequence[int | None], top: int) -> float:
    """Share of the parts found in the top results."""
    return len(_found(ranks, top)) / len(ranks)


def ndcg(ranks: Sequence[int | None], top: int) -> float:
    """1 if every part is found as early as possible, less the later they come.

    Best possible means one part per rank: 1, 2, 3... When one result holds several parts, the
    extra ones count as if they came on the next ranks. Otherwise the score could pass 1.
    """
    found = _found(ranks, top)
    score = sum(_credit(max(rank, turn)) for turn, rank in enumerate(found, 1))
    return score / sum(_credit(rank) for rank in range(1, min(len(ranks), top) + 1))


def mean_interval(values: Sequence[float], *, draws: int = 10_000) -> tuple[float, float]:
    """95% interval for the mean, by drawing the same number of values again and again.

    To compare two searches, give the difference for each question. Same values, same interval.
    """
    if not values:
        raise ValueError("no values")
    draw = random.Random(0)  # noqa: S311 - not for secrets
    means = sorted(sum(draw.choices(values, k=len(values))) / len(values) for _ in range(draws))
    cut = draws // 40  # 2.5% on each side
    return means[cut], means[-cut - 1]


def _found(ranks: Sequence[int | None], top: int) -> list[int]:
    if not ranks:
        raise ValueError("no parts: this question has no answer to find")
    return sorted(rank for rank in ranks if rank is not None and rank <= top)


def _credit(rank: int) -> float:
    return 1 / log2(rank + 1)
