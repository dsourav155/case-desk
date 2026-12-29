"""Joins several ranked lists into one."""

from collections.abc import Sequence
from math import fsum


def merge(
    *lists: Sequence[str], k: int = 60, weights: Sequence[float] | None = None
) -> list[tuple[str, float]]:
    """Ids with their scores, best first. No id may be twice in one list.

    Reciprocal rank fusion: an id gets 1 / (k + place) from each list it is in. Only places count,
    because scores of different kinds of search can't be compared. The larger k is, the more it
    helps to be in several lists, and the less to be first in one. A list with weight 2 counts
    double.
    """
    shares: dict[str, list[float]] = {}
    for weight, ids in zip(weights or [1] * len(lists), lists, strict=True):
        for place, id in enumerate(ids, 1):
            shares.setdefault(id, []).append(weight / (k + place))
    # fsum is exact in any order, so equal scores stay equal.
    scores = [(id, fsum(share)) for id, share in shares.items()]
    return sorted(scores, key=lambda scored: (-scored[1], scored[0]))


def merge_searches(by_words: Sequence[str], by_meaning: Sequence[str]) -> list[tuple[str, float]]:
    """Meaning counts double: it found far more answers in the tuning questions than words did."""
    return merge(by_words, by_meaning, weights=(1, 2))
