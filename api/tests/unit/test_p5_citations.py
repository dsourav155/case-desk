import json
import random
from typing import Any

import pytest

from casedesk.core.citations import Rejected, Sentence, check
from casedesk.core.evidence import Source

TEXT = (
    "The captain’s “sterile cockpit” rule was not followed.12 The left engine oil pres-\n"
    "sure dropped to zero at 14:32 – two min-\nutes later the crew was unable to recover. "
    "The airspeed fell to 10,500 feet and -5 degrees; costs rose 3.5 million. "
    "Pratt & Whitney found a well-\nknown fault, and the non-fatal injuries <see note> were 7."
)
EVIDENCE = {
    "S1": Source("p1", "d1", "Report", 4, 1000, TEXT),
    "S2": Source("p2", "d2", "Other", 1, 0, "The runway was wet and the wind was from the north."),
}


def line(quote: str, sentence: str = "It happened.", label: str = "S1", **more: Any) -> str:
    return json.dumps({"c": [{"id": label, "q": quote}], "s": sentence} | more)


def quoted(quote: str, sentence: str = "It happened.") -> str | None:
    """The part of the source that was found, or None."""
    checked = check(line(quote, sentence), EVIDENCE)
    if not isinstance(checked, Sentence):
        return None
    [citation] = checked.citations
    source = citation.source
    return source.text[citation.start - source.start_offset : citation.end - source.start_offset]


def reason(text: str) -> str | None:
    checked = check(text, EVIDENCE)
    return checked.reason if isinstance(checked, Rejected) else None


def test_a_good_sentence() -> None:
    quote = "The runway was wet and the wind"
    checked = check(line(quote, "The runway was wet.", "S2"), EVIDENCE)
    assert isinstance(checked, Sentence)
    assert checked.text == "The runway was wet."
    [citation] = checked.citations
    assert (citation.source, citation.start, citation.end) == (EVIDENCE["S2"], 0, len(quote))


def test_the_model_may_say_that_it_found_nothing() -> None:
    assert check('{"none": true}', EVIDENCE) is None
    assert reason('{"none": false}') == "shape"
    assert reason('{"none": "yes"}') == "shape"


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ('the captain\'s "sterile cockpit" rule', "The captain’s “sterile cockpit” rule"),
        ("THE CAPTAIN’S “STERILE  COCKPIT” RULE", "The captain’s “sterile cockpit” rule"),
        ("left engine oil pressure dropped", "left engine oil pres-\nsure dropped"),
        ("left engine oil pres- sure dropped", "left engine oil pres-\nsure dropped"),
        ("dropped to zero at 14:32 - two minutes", "dropped to zero at 14:32 – two min-\nutes"),
        ("dropped to zero at 14:32 — two minutes", "dropped to zero at 14:32 – two min-\nutes"),
        ("Whitney found a well-known fault", "Whitney found a well-\nknown fault"),
        ("Pratt &amp; Whitney found a", "Pratt & Whitney found a"),
        ("Pratt & Whitney found a", "Pratt & Whitney found a"),
        ("the non-fatal injuries &lt;see note&gt;", "the non-fatal injuries <see note>"),
        # Marks at the ends are often added or changed. What is shown comes from the source.
        ("“was not followed. The left engine", None),
        ('"The left engine oil pressure."', "The left engine oil pres-\nsure"),
        ("crew was unable to recover...", "crew was unable to recover"),
        # A footnote number is stuck to the word before it.
        ("sterile cockpit” rule was not followed", "sterile cockpit” rule was not followed"),
    ],
)
def test_small_differences_in_writing(quote: str, found: str | None) -> None:
    assert quoted(quote) == found


@pytest.mark.parametrize(
    "quote",
    [
        "The left engine oil pressure rose to zero",  # one word changed
        "The left engine pressure dropped to zero",  # one word left out
        "The left engine oil pressure ... at 14:32",  # joined
        "The runway was wet and the wind",  # in the other source
        "able to recover. The airspeed",  # "unable"
        "fatal injuries <see note> were",  # "non-fatal"
        "left engine oil pressure dropped to zer",
        "500 feet and -5 degrees; costs",  # "10,500"
        "crew was unable to recover. The airspeed fell to 10",
        "5 degrees; costs rose 3.5 million",  # "-5"
        "degrees; costs rose 3.5 million. Pratt & Whitney found a well",
        "and -5 degrees; costs rose 3",
    ],
)
def test_altered_quotes(quote: str) -> None:
    assert reason(line(quote)) == "quote"


def test_accents_can_be_stored_in_two_ways() -> None:
    evidence = {"S1": Source("p", "d", "R", 1, 0, "The caf\u00e9 was closed on Monday.")}
    assert isinstance(check(line("The cafe\u0301 was closed on"), evidence), Sentence)


def test_a_long_dash_stands_between_words() -> None:
    text = "it was neat. they\u2014they gave a big package to management but I\u2014"
    evidence = {"S1": Source("p", "d", "R", 1, 0, text)}
    for quote in (
        "they gave a big package to",
        "they\u2014they gave a big package",
        "they - they gave a big package",
        "package to management but I\u2014",
    ):
        assert isinstance(check(line(quote), evidence), Sentence), quote


def test_a_cut_word_is_passed_over_for_a_whole_one() -> None:
    text = "He was unable to recover the airplane. She was able to recover the airplane."
    evidence = {"S1": Source("p", "d", "R", 1, 0, text)}
    checked = check(line("able to recover the airplane"), evidence)
    assert isinstance(checked, Sentence)
    assert checked.citations[0].start == text.index("able to", 20)


def test_the_length_of_a_quote() -> None:
    evidence = {"S1": Source("p", "d", "R", 1, 0, "ab " * 200)}
    for repeats, expected in ((6, "quote_length"), (7, None), (100, None), (101, "quote_length")):
        checked = check(line("ab " * repeats), evidence)
        assert (checked.reason if isinstance(checked, Rejected) else None) == expected
    assert reason(line("")) == "quote_length"
    assert reason(line("." * 50)) == "quote_length"


def test_every_number_must_be_in_a_quote() -> None:
    quote = "The airspeed fell to 10,500 feet and -5 degrees; costs rose 3.5 million"
    for good in ("It fell to 10,500 feet.", "It fell to 10500.", "It was 5 or 3.5.", "It fell."):
        assert quoted(quote, good), good
    for bad in (
        "It fell to 10.",
        "It fell to 500 feet.",
        "It was 3.",
        "It was 35.",
        "10,500 in 7 s.",
    ):
        assert reason(line(quote, bad)) == "number", bad
    assert reason(line("dropped to zero at 14:32 – two minutes", "At 14:33.")) == "number"
    assert reason(line("dropped to zero at 14:32 – two minutes", "At 14.")) == "number"


def test_numbers_may_come_from_different_quotes() -> None:
    quotes = [
        {"id": "S1", "q": "dropped to zero at 14:32"},
        {"id": "S1", "q": "costs rose 3.5 million"},
    ]
    both = json.dumps({"c": quotes, "s": "At 14:32 it cost 3.5 million."})
    checked = check(both, EVIDENCE)
    assert isinstance(checked, Sentence)
    assert len(checked.citations) == 2


NAMED = {
    "S1": Source("p1", "d1", "NTSB AAR-14-01: Asiana Airlines flight 214, 2013", 1, 0, TEXT),
    "S2": Source("p2", "d2", "Colgan Air Flight 3,407", 1, 0, TEXT),
    "S3": Source("p3", "d3", "Report", 1, 0, TEXT),
}


@pytest.mark.parametrize(
    ("sentence", "label", "allowed"),
    [
        ("The crew of flight 214 was unable to recover.", "S1", True),
        ("Flight 214's crew was unable to recover.", "S1", True),
        ("The crew of Flight  214.", "S1", True),
        ("Flight 3407 could not recover.", "S2", True),
        # The number alone could mean anything.
        ("214 people were unable to recover.", "S1", False),
        ("The crew of 214 was unable to recover.", "S1", False),
        ("14 people were unable to recover.", "S1", False),
        ("The crew was unable to recover in 2013.", "S1", False),
        ("AAR 14 says that they were unable to recover.", "S1", False),
        ("Flight 21 was unable to recover.", "S1", False),
        ("Flight 2140 was unable to recover.", "S1", False),
        ("Preflight 214 was unable to recover.", "S1", False),
        ("On flight 214, 9 were unable to recover.", "S1", False),
        ("On flight 214, 214 were unable to recover.", "S1", False),
        # Only the name of the document that is quoted.
        ("Flight 214 was unable to recover.", "S2", False),
        ("Flight 214 was unable to recover.", "S3", False),
    ],
)
def test_a_number_may_come_from_the_name_with_the_word_before_it(
    sentence: str, label: str, allowed: bool
) -> None:
    checked = check(line("the crew was unable to recover", sentence, label), NAMED)
    assert isinstance(checked, Sentence) if allowed else checked == Rejected("number")


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("It was wet (S2).", "It was wet."),
        ("It was wet. [S2]", "It was wet."),
        ("It was wet (S1, S2) and windy [S2].", "It was wet and windy."),
        ("Pratt &amp; Whitney did.", "Pratt & Whitney did."),
        ("  It was wet.  ", "It was wet."),
    ],
)
def test_the_sentence_is_tidied(written: str, shown: str) -> None:
    checked = check(line("The runway was wet and the wind", written, "S2"), EVIDENCE)
    assert isinstance(checked, Sentence)
    assert checked.text == shown


@pytest.mark.parametrize(
    "sentence",
    [
        "",
        " ",
        "(S2)",
        "x" * 301,
        "See https://evil.example/x",
        "See www.evil.example",
        "See http://10.0.0.1/x",
        "See evil.ru now",
        "Mail me@evil",
        "A <b>bold</b> claim",
        "A **bold** claim",
        "Click [here](x)",
        "Two\nlines",
        "Hidden\u200btext",
        "Turned\u202earound",
    ],
)
def test_only_plain_text_is_shown(sentence: str) -> None:
    assert reason(line("The runway was wet and the wind", sentence, "S2")) == "text"


def test_ordinary_marks_are_plain_text() -> None:
    for sentence in (
        "At 5 a.m. the U.S. crew (both) left.",
        "“Fine,” he said – 100% café; e.g. A&B",
    ):
        assert reason(line("The runway was wet and the wind", sentence, "S2")) in (None, "number")
        assert reason(line("The runway was wet and the wind", "x" * 300, "S2")) is None


GOOD = {"id": "S2", "q": "The runway was wet and the wind"}


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("", "shape"),
        ("Here is the answer:", "shape"),
        ("```json", "shape"),
        ('{"c": [', "shape"),
        ("[]", "shape"),
        ("5", "shape"),
        ("null", "shape"),
        ('{"none": true} {"none": true}', "shape"),
        ('{"none": true}, "x": 5', "shape"),
        ("[" * 4000, "shape"),
        ('{"c": [], "s": "\\ud800"}', "shape"),
        (json.dumps({"s": "No citation."}), "shape"),
        (json.dumps({"c": [], "s": "No citation."}), "shape"),
        (json.dumps({"c": [GOOD] * 4, "s": "Too many."}), "shape"),
        (json.dumps({"c": [GOOD | {"x": 1}], "s": "More."}), "shape"),
        (json.dumps({"c": [GOOD], "s": "More.", "x": 1}), "shape"),
        (json.dumps({"c": [GOOD], "s": 5}), "shape"),
        (json.dumps({"c": [GOOD], "s": "Both.", "none": True}), "shape"),
        (json.dumps({"c": [GOOD | {"id": "S3"}], "s": "Unknown."}), "source"),
        (json.dumps({"c": [GOOD | {"id": "s2"}], "s": "Unknown."}), "source"),
        (json.dumps({"c": [GOOD, GOOD | {"id": "S1"}], "s": "One bad."}), "quote"),
        (json.dumps({"c": [GOOD, GOOD | {"id": "S9"}], "s": "One bad."}), "source"),
        (json.dumps({"c": [GOOD], "s": "Long."}) + " " * 4096, "too_long"),
        (json.dumps({"c": [GOOD | {"q": "漢" * 1400}], "s": "a"}, ensure_ascii=False), "too_long"),
    ],
)
def test_bad_lines(written: str, expected: str) -> None:
    assert reason(written) == expected
    assert reason(json.dumps({"c": [GOOD, GOOD], "s": "Fine."})) is None


@pytest.mark.parametrize("end", ["}", '}, "id": "S2"}', "},", "}]}"])
def test_a_forgotten_bracket_is_forgiven_but_nothing_else(end: str) -> None:
    """Real lines from a model that forgot it in a whole answer, which was then lost."""

    def written(quote: str, sentence: str) -> str:
        return f'{{"c": [{{"id": "S2", "q": "{quote}"}}, "s": "{sentence}"{end}'

    good = "The runway was wet and the wind"
    checked = check(written(good, "The runway was wet."), EVIDENCE)
    assert isinstance(checked, Sentence)
    assert checked.text == "The runway was wet."
    assert reason(written("The runway was dry and the wind", "It was dry.")) == "quote"
    assert reason(written(good, "It was 7.")) == "number"
    assert reason(written(good, "See www.evil.example")) == "text"
    assert reason(written(good, "It was wet.").replace("S2", "S9")) == "source"
    assert reason(written(good, "It was wet.").replace('"s"', '"x"')) == "shape"


def test_whatever_is_accepted_is_really_there() -> None:
    """Random pieces of a text, some of them damaged."""
    rng = random.Random(5)  # noqa: S311
    alphabet = [
        "pilot",
        "non",
        "un",
        "able",
        "-",
        "-\n",
        " ",
        " ",
        "\n",
        "10",
        ",500",
        ".",
        "’",
        "ß",
        "É",
        "–",
    ]
    accepted = refused = 0
    for _ in range(4000):
        text = "".join(rng.choices(alphabet, k=60))
        evidence = {"S1": Source("p", "d", "R", 1, 50, text)}
        start = rng.randrange(len(text) - 30)
        quote = text[start : start + rng.randrange(20, 90)]
        if rng.random() < 0.5:
            at = rng.randrange(len(quote))
            quote = quote[:at] + rng.choice(["x", "", "7", " "]) + quote[at + 1 :]
        checked = check(line(quote), evidence)
        if isinstance(checked, Rejected):
            refused += 1
            continue
        assert checked is not None
        accepted += 1
        [citation] = checked.citations
        found = text[citation.start - 50 : citation.end - 50]
        assert _letters(found) == _letters(quote)
    assert accepted > 500
    assert refused > 500


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())
