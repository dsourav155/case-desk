"""Search by meaning, measured from vectors saved in a file. Needs no database and no account.

It compares the question with every passage, so the same file always gives the same numbers.
"""

import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from casedesk.core.metrics import Place, ndcg, part_ranks, recall
from casedesk.evals.gold import Group, NotMeasurable, Question

SHOWN = 50  # ranks looked at, to see how far off a missed answer was


@dataclass(frozen=True, slots=True)
class Vectors:
    model: str
    places: Sequence[Place]
    passages: Sequence[Sequence[float]]  # one for each place
    questions: Mapping[str, Sequence[float]]  # by the question's text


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
            questions = zip(saved["questions"], saved["asked"], strict=True)
            return Vectors(
                str(saved["model"]), places, saved["passages"], {str(q): v for q, v in questions}
            )
    except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile) as error:
        raise NotMeasurable(f"{file}: {error}\nMake it with: casedesk vectors") from None


def nearest(vectors: Vectors, question: str, limit: int) -> list[Place]:
    passages = np.asarray(vectors.passages, dtype=np.float32)
    asked = np.asarray(vectors.questions[question], dtype=np.float32)
    likeness = passages @ asked / np.linalg.norm(passages, axis=1)
    return [vectors.places[i] for i in np.argsort(-likeness, kind="stable")[:limit].tolist()]


def measure(questions: Sequence[Question], vectors: Vectors, group: Group) -> list[Result]:
    chosen = [question for question in questions if question.set == group]
    if not chosen:
        raise NotMeasurable(f"there are no {group} questions")
    documents = {place.document for place in vectors.places}
    results = []
    for question in chosen:
        if question.question not in vectors.questions:
            raise NotMeasurable(f"{question.id} has no saved vector. Run: casedesk vectors")
        if any(span.document_sha not in documents for span in question.spans):
            raise NotMeasurable(f"{question.id} is about a document that has no saved vectors")
        parts = [[Place(s.document_sha, s.start, s.end) for s in part] for part in question.parts]
        ranks = part_ranks(parts, nearest(vectors, question.question, SHOWN))
        results.append(Result(question, ranks, recall(ranks, 5), ndcg(ranks, 10)))
    return results
