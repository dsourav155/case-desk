"""Compares ways of searching, from one saved file. Needs no database and no account.

The file has what the word searches found, and all vectors. Meaning is compared with every
passage, so the same file always gives the same numbers.
"""

import csv
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Literal, get_args

import numpy as np

from casedesk.core.fusion import merge_searches
from casedesk.core.metrics import Place, mean_interval, ndcg, part_ranks, recall
from casedesk.evals.gold import Group, NotMeasurable, Question, read_gold

type Search = Literal["built-in", "words", "meaning", "both"]
SEARCHES: tuple[Search, ...] = get_args(Search.__value__)
SAVED: tuple[Search, ...] = ("built-in", "words")  # the others are worked out here

SHOWN = 50  # as many as the app takes from each list


@dataclass(frozen=True, slots=True)
class Vectors:
    model: str
    places: Sequence[Place]
    passages: Sequence[Sequence[float]]  # one for each place
    questions: Mapping[str, Sequence[float]]  # by the question's text
    lists: Mapping[str, Mapping[str, Sequence[int]]]  # search, question: numbers of the places


@dataclass(frozen=True, slots=True)
class Result:
    question: Question
    ranks: list[int | None]
    recall: float
    ndcg: float


def save(file: Path, vectors: Vectors) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        file,
        allow_pickle=False,
        model=np.array(vectors.model),
        documents=np.array([place.document for place in vectors.places]),
        positions=np.array([(place.start, place.end) for place in vectors.places]),
        passages=np.array(vectors.passages, dtype=np.float32),
        questions=np.array(list(vectors.questions)),
        asked=np.array(list(vectors.questions.values()), dtype=np.float32),
        **{
            search: np.array(
                [[*found[q], *[-1] * (SHOWN - len(found[q]))] for q in vectors.questions]
            )
            for search, found in vectors.lists.items()
        },
    )


def load(file: Path) -> Vectors:
    try:
        with np.load(file, allow_pickle=False) as saved:
            places = [
                Place(str(document), int(start), int(end))
                for document, (start, end) in zip(
                    saved["documents"], saved["positions"], strict=True
                )
            ]
            questions = [str(question) for question in saved["questions"]]
            lists: dict[str, dict[str, list[int]]] = {
                search: {
                    question: [number for number in found if number >= 0]
                    for question, found in zip(questions, saved[search].tolist(), strict=True)
                }
                for search in SAVED
            }
            asked = dict(zip(questions, saved["asked"], strict=True))
            return Vectors(str(saved["model"]), places, saved["passages"], asked, lists)
    except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile) as error:
        raise NotMeasurable(f"{file}: {error}\nMake it with: casedesk vectors") from None


def nearest(vectors: Vectors, question: str, limit: int) -> list[Place]:
    return [vectors.places[number] for number in _nearest(vectors, question, limit)]


def _nearest(vectors: Vectors, question: str, limit: int) -> list[int]:
    passages = np.asarray(vectors.passages, dtype=np.float32)
    asked = np.asarray(vectors.questions[question], dtype=np.float32)
    likeness = passages @ asked / np.linalg.norm(passages, axis=1)
    numbers: list[int] = np.argsort(-likeness, kind="stable")[:limit].tolist()
    return numbers


def found(vectors: Vectors, question: str, search: Search) -> list[int]:
    if search == "meaning":
        return _nearest(vectors, question, SHOWN)
    if search == "both":
        # As text of equal length, the numbers keep their order when scores are equal.
        words = [f"{number:09}" for number in found(vectors, question, "words")]
        meaning = [f"{number:09}" for number in found(vectors, question, "meaning")]
        return [int(id) for id, _ in merge_searches(words, meaning)]
    return list(vectors.lists[search][question])


def measure(
    questions: Sequence[Question], vectors: Vectors, group: Group, search: Search = "meaning"
) -> list[Result]:
    chosen = [question for question in questions if question.set == group]
    if not chosen:
        raise NotMeasurable(f"there are no {group} questions")
    documents = {place.document for place in vectors.places}
    results = []
    for question in chosen:
        if question.question not in vectors.questions:
            raise NotMeasurable(f"{question.id} has no saved vector. Run: casedesk vectors")
        if search in SAVED and question.question not in vectors.lists.get(search, {}):
            raise NotMeasurable(f"{question.id} has no saved results. Run: casedesk vectors")
        if any(span.document_sha not in documents for span in question.spans):
            raise NotMeasurable(f"{question.id} is about a document that has no saved vectors")
        parts = [[Place(s.document_sha, s.start, s.end) for s in part] for part in question.parts]
        ranks = part_ranks(
            parts, [vectors.places[number] for number in found(vectors, question.question, search)]
        )
        results.append(Result(question, ranks, recall(ranks, 5), ndcg(ranks, 10)))
    return results


def report(gold: Path, vectors: Path, group: Group, folder: Path) -> None:
    """Prints how the searches compare, and saves the ranks for each question."""
    saved = load(vectors)
    questions = read_gold(gold)
    results = {search: measure(questions, saved, group, search) for search in SEARCHES}
    rows = [
        [each[0].question.id, *(_ranks(result) for result in each), each[0].question.question]
        for each in zip(*results.values(), strict=True)
    ]
    header = ["id", *SEARCHES, "question"]
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{group}.csv").open("w", encoding="utf-8", newline="") as out:
        csv.writer(out, lineterminator="\n").writerows([header, *rows])

    print(f"Rank of each answer ({saved.model}, {len(saved.places)} passages)")
    for id, *ranks, text in [header, *rows]:
        print(f"{id:<5}" + "".join(f"{rank:>9}" for rank in ranks) + f"  {text}")
    print(f"\n{'':<16}{'Recall@5 (95% interval)':<28}nDCG@10 (95% interval)")
    scores = {
        search: ([result.recall for result in each], [result.ndcg for result in each])
        for search, each in results.items()
    }
    for search, (recalls, ndcgs) in scores.items():
        print(f"{search:<16}{_mean(recalls):<28}{_mean(ndcgs)}")
    better, worse = scores["both"], scores["meaning"]
    changes = [
        [b - w for b, w in zip(*pair, strict=True)] for pair in zip(better, worse, strict=True)
    ]
    print(f"{'both - meaning':<16}{_mean(changes[0], '+'):<28}{_mean(changes[1], '+')}")


def _ranks(result: Result) -> str:
    return " ".join(str(rank or "-") for rank in result.ranks)


def _mean(values: Sequence[float], sign: str = "") -> str:
    low, high = mean_interval(values)
    return f"{fmean(values):{sign}.3f} ({low:{sign}.3f} to {high:{sign}.3f})"
