"""Cuts a text into overlapping passages."""

import re

# Longer runs without a space count as several words, so that text without spaces can't become one
# enormous passage.
WORD = re.compile(r"\S{1,30}")
SENTENCE_END = re.compile(r"""[.!?]["'”’)\]]*$""")


def split(text: str, size: int = 220, overlap: int = 40) -> list[tuple[int, int]]:
    """The (start, end) of each passage, so that `text[start:end]` is the passage.

    A passage has at most `size` words and repeats the last `overlap` words of the one before. It
    stops early at a sentence end, if there is one in its last quarter.
    """
    quarter = size // 4
    if not 0 <= overlap < size - quarter:
        raise ValueError("overlap must be 0 or more, and less than three quarters of size")
    words = [word.span() for word in WORD.finditer(text)]
    passages: list[tuple[int, int]] = []
    first, last = 0, 0  # last is the word after the passage
    while last < len(words):
        first = max(0, last - overlap)
        last = min(first + size, len(words))
        if last < len(words):
            for end in range(last, last - quarter, -1):
                if SENTENCE_END.search(text, *words[end - 1]):
                    last = end
                    break
        passages.append((words[first][0], words[last - 1][1]))
    return passages
