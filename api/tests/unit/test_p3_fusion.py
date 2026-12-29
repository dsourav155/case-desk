"""A place in a list is worth 1 / (60 + place). Places in several lists add up."""

from itertools import permutations

import pytest

from casedesk.core.fusion import merge, merge_searches


def test_worked_out_by_hand() -> None:
    # a: 1/61 + 1/63 = 0.016393 + 0.015873 = 0.032266
    # b: 1/62 + 1/61 = 0.016129 + 0.016393 = 0.032522
    # c: 1/63        = 0.015873
    # d:        1/62 = 0.016129
    merged = merge(["a", "b", "c"], ["b", "d", "a"])
    assert [id for id, _ in merged] == ["b", "a", "d", "c"]
    assert [score for _, score in merged] == pytest.approx(
        [0.032522, 0.032266, 0.016129, 0.015873], abs=0.000001
    )


def test_fair_in_both_lists_beats_first_in_one() -> None:
    # both: 2 x 1/70 = 0.02857      first: 1/61 = 0.01639
    fillers = [f"x{number}" for number in range(8)]
    others = [f"y{number}" for number in range(9)]
    merged = merge(["first", *fillers, "both"], [*others, "both"])
    assert merged[0][0] == "both"


def test_equal_scores_are_ordered_by_id() -> None:
    assert [id for id, _ in merge(["b", "a"], ["a", "b"])] == ["a", "b"]
    assert [id for id, _ in merge(["z"], ["y"])] == ["y", "z"]


def test_the_order_of_the_lists_does_not_matter() -> None:
    lists = [["a", "b", "c", "d"], ["c", "a", "d", "b"], ["d", "c", "b", "a"]]
    assert len({tuple(merge(*order)) for order in permutations(lists)}) == 1


def test_one_list_keeps_its_order() -> None:
    assert [id for id, _ in merge(["c", "a", "b"], [])] == ["c", "a", "b"]
    assert [id for id, _ in merge([], ["c", "a", "b"])] == ["c", "a", "b"]


def test_nothing_found() -> None:
    assert merge([], []) == []


def test_a_heavier_list_counts_more() -> None:
    # a: 1/61 + 3/62 = 0.016393 + 0.048387 = 0.064780
    # b: 1/62 + 3/61 = 0.016129 + 0.049180 = 0.065309
    merged = merge(["a", "b"], ["b", "a"], weights=(1, 3))
    assert [id for id, _ in merged] == ["b", "a"]
    assert [score for _, score in merged] == pytest.approx([0.065309, 0.064780], abs=0.000001)


def test_every_list_needs_a_weight() -> None:
    with pytest.raises(ValueError):
        merge(["a"], ["b"], weights=(1,))


def test_meaning_counts_double() -> None:
    assert merge_searches(by_words=["w"], by_meaning=["m"]) == [("m", 2 / 61), ("w", 1 / 61)]
