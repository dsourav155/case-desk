"""Every expected number here was worked out by hand, as the comments show.

Credit for a rank is 1 / log2(rank + 1): rank 1 gives 1, rank 2 gives 0.6309, rank 3 gives 0.5.
"""

from itertools import product

import pytest

from casedesk.core.metrics import Place, covers, mean_interval, ndcg, part_ranks, recall

A = Place("a", 100, 200)
B = Place("a", 500, 600)
C = Place("b", 100, 200)
OTHER = Place("c", 0, 1000)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (100, 200, True),  # exactly the place
        (0, 1000, True),  # all of it and more
        (120, 180, True),  # 60 of 100, from inside
        (0, 150, True),  # the first 50 of 100: exactly half
        (0, 149, False),  # 49 of 100
        (150, 300, True),  # the last 50 of 100
        (151, 300, False),
        (200, 300, False),  # only touches it
        (300, 400, False),
        (0, 50, False),
    ],
)
def test_a_passage_must_hold_half_of_the_place(start: int, end: int, expected: bool) -> None:
    assert covers(Place("a", start, end), A) is expected
    assert not covers(Place("b", start, end), A)  # the same positions in another document


def test_half_of_an_odd_length_is_rounded_up() -> None:
    place = Place("a", 0, 5)
    assert covers(Place("a", 0, 3), place)
    assert not covers(Place("a", 0, 2), place)


def test_rank_of_each_part() -> None:
    assert part_ranks([[A], [B]], [OTHER, B, OTHER, A]) == [4, 2]
    assert part_ranks([[A], [B]], [A, OTHER]) == [1, None]
    assert part_ranks([[A]], []) == [None]


def test_any_place_of_a_part_is_enough_and_the_first_one_counts() -> None:
    assert part_ranks([[A, C]], [OTHER, C, A]) == [2]
    assert part_ranks([[A, C], [B]], [OTHER, C, A]) == [2, None]


def test_one_passage_can_hold_two_parts() -> None:
    assert part_ranks([[A], [B]], [Place("a", 0, 1000)]) == [1, 1]


def test_halves_in_two_passages_do_not_add_up() -> None:
    assert part_ranks([[A]], [Place("a", 0, 140), Place("a", 160, 300)]) == [None]


@pytest.mark.parametrize(
    ("ranks", "expected"),
    [
        ([1], 1),
        ([5], 1),
        ([6], 0),  # found, but too late
        ([None], 0),
        ([1, None], 1 / 2),
        ([5, 6], 1 / 2),
        ([2, 2, None], 2 / 3),
    ],
)
def test_recall_at_5(ranks: list[int | None], expected: float) -> None:
    assert recall(ranks, 5) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("ranks", "expected"),
    [
        ([1], 1),
        ([2], 0.63093),  # 1 / log2(3)
        ([3], 0.5),  # 1 / log2(4)
        ([10], 0.28906),  # 1 / log2(11)
        ([11], 0),
        ([None], 0),
        # Two parts: the best possible is ranks 1 and 2, 1 + 0.63093 = 1.63093.
        ([1, 2], 1),
        ([2, 1], 1),
        ([1, 3], 0.91972),  # (1 + 0.5) / 1.63093
        ([1, None], 0.61315),  # 1 / 1.63093
        ([None, 3], 0.30657),  # 0.5 / 1.63093
        # Both in one passage. At rank 1 that is perfect, not better than perfect.
        ([1, 1], 1),
        ([3, 3], 0.61315),  # (0.5 + 0.5) / 1.63093
        # Three parts: the best possible is 1 + 0.63093 + 0.5 = 2.13093.
        ([1, 1, 4], 0.96747),  # (1 + 0.63093 + 0.43068) / 2.13093
    ],
)
def test_ndcg_at_10(ranks: list[int | None], expected: float) -> None:
    assert ndcg(ranks, 10) == pytest.approx(expected, abs=0.00001)


def test_ndcg_is_never_above_1_and_never_rewards_a_later_rank() -> None:
    for ranks in product([1, 2, 3, 4], repeat=3):
        score = ndcg(ranks, 10)
        assert 0 < score <= 1
        assert ndcg([ranks[0] + 1, *ranks[1:]], 10) <= score


def test_more_parts_than_results_can_still_be_perfect() -> None:
    assert ndcg([1, 2, None], 2) == pytest.approx(1)


def test_a_question_without_an_answer_has_no_score() -> None:
    for score in (recall, ndcg):
        with pytest.raises(ValueError, match="no parts"):
            score([], 5)


def test_interval_when_every_value_is_the_same() -> None:
    assert mean_interval([0.5] * 30) == (0.5, 0.5)


def test_interval_worked_out_by_hand() -> None:
    # Two values, 0 and 1. Drawing two gives a mean of 0, 0.5 or 1 with chances 1/4, 1/2, 1/4,
    # so both ends of the middle 95% are the extremes.
    assert mean_interval([0, 1]) == (0, 1)
    # Five values, one of them 1. The mean is 0 with chance 0.8^5 = 33%; 0.6 or less with
    # chance 99.3%; 0.4 or less with chance 94.2%. So the middle 95% goes from 0 to 0.6.
    assert mean_interval([1, 0, 0, 0, 0]) == pytest.approx((0, 0.6))


def test_interval_is_close_to_the_usual_formula_for_many_values() -> None:
    # 200 zeros and 200 ones: mean 0.5, spread 0.5, so 0.5 ± 1.96 x 0.5 / sqrt(400) = 0.5 ± 0.049.
    low, high = mean_interval([0, 1] * 200)
    assert low == pytest.approx(0.451, abs=0.004)
    assert high == pytest.approx(0.549, abs=0.004)


def test_interval_is_the_same_every_time_and_keeps_minus_signs() -> None:
    differences = [-0.5, 0, 0, 0.5, 1, 0, -1, 0.5]
    low, high = mean_interval(differences)
    assert (low, high) == mean_interval(differences)
    assert low < 0 < high


def test_no_values_no_interval() -> None:
    with pytest.raises(ValueError, match="no values"):
        mean_interval([])
