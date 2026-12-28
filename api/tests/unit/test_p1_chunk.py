import itertools
import random
import re

import pytest

from casedesk.core.chunk import split


def passages(text: str, size: int, overlap: int) -> list[str]:
    return [text[start:end] for start, end in split(text, size, overlap)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", []),
        (" \n\t ", []),
        ("a", ["a"]),
        ("  a b\n", ["a b"]),
        ("a b c d", ["a b c d"]),  # exactly one window
        ("a b c d e", ["a b c d", "d e"]),
        ("a b c d e f g h i j", ["a b c d", "d e f g", "g h i j"]),
        ("a  b\nc\n\nd e", ["a  b\nc\n\nd", "d e"]),  # the space between words is kept as it is
    ],
)
def test_windows_of_four_words_overlapping_by_one(text: str, expected: list[str]) -> None:
    assert passages(text, 4, 1) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Windows of 8 words, so a sentence end counts if it is one of the last 2.
        ("1 2 3 4 5 6 7. 8 9 10", ["1 2 3 4 5 6 7.", "6 7. 8 9 10"]),
        ("1 2 3 4 5 6 7. 8! 9 10", ["1 2 3 4 5 6 7. 8!", "7. 8! 9 10"]),  # the nearest one wins
        ("1 2 3 4 5 6. 7 8 9 10", ["1 2 3 4 5 6. 7 8", "7 8 9 10"]),  # too early
        ('1 2 3 4 5 6 "7?") 8 9 10', ['1 2 3 4 5 6 "7?")', '6 "7?") 8 9 10']),
        ("1 2 3 4 5 6 7.5 8 9 10", ["1 2 3 4 5 6 7.5 8", "7.5 8 9 10"]),  # not a sentence end
        ("1 2 3 4 5 6 7. 8", ["1 2 3 4 5 6 7. 8"]),  # fits, so nothing to move
    ],
)
def test_a_window_ends_at_a_sentence_if_one_ends_nearby(text: str, expected: list[str]) -> None:
    assert passages(text, 8, 2) == expected


def test_default_size_and_overlap() -> None:
    words = [str(number) for number in range(400)]
    expected = [" ".join(words[:220]), " ".join(words[180:])]
    assert passages(" ".join(words), 220, 40) == expected
    assert split(" ".join(words)) == split(" ".join(words), 220, 40)


def test_text_without_spaces_still_gives_small_passages() -> None:
    """Otherwise one passage could be the whole document, more than the model can read."""
    text = "x" * 100_000
    found = split(text)
    assert max(end - start for start, end in found) <= 220 * 30
    assert found[0][0] == 0
    assert found[-1][1] == len(text)
    assert all(after[0] < before[1] for before, after in itertools.pairwise(found))


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (4, -1), (4, 3), (4, 4), (1, 1)])
def test_sizes_that_could_never_finish_are_refused(size: int, overlap: int) -> None:
    with pytest.raises(ValueError, match="overlap"):
        split("a b c", size, overlap)


@pytest.mark.parametrize("seed", range(300))
def test_rules_hold_for_random_text(seed: int) -> None:
    pick = random.Random(seed)  # noqa: S311
    pieces = [
        "a",
        "word",
        "End.",
        "Why?",
        "3.5",
        "x" * 70,
        "é",
        "日本語",
        "🙂",
        "\n",
        "  ",
        "\u00a0",
    ]
    text = "".join(
        pick.choice(pieces) + pick.choice(["", " ", " ", "\n"]) for _ in range(pick.randrange(200))
    )
    size = pick.randint(1, 30)
    overlap = pick.randrange(size - size // 4)
    found = split(text, size, overlap)

    for start, end in found:
        assert text[start:end] == text[start:end].strip() != ""
        assert len(re.findall(r"\S{1,30}", text[start:end])) <= size
    for before, after in itertools.pairwise(found):
        assert before[0] < after[0]
        assert before[1] < after[1]
    covered = {place for start, end in found for place in range(start, end)}
    assert all(place in covered or char.isspace() for place, char in enumerate(text))
