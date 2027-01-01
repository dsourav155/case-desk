"""Compares models on whole answers, made exactly as the app makes them.

Every answer is kept in a file, one for each model, so a run can stop when the day's allowance is
used up and go on later. The table comes from those files and costs nothing.
"""

import csv
import time
from collections import Counter
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import aclosing
from datetime import timedelta
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from casedesk.answer.service import Asker, Finished, Quote, Shown, answer
from casedesk.core.ids import new_id
from casedesk.db.search import Pool
from casedesk.db.usage import count_for
from casedesk.evals.gold import BadGoldFile, Question, read_gold
from casedesk.evals.label import Source
from casedesk.llm.client import (
    BudgetExceeded,
    ChatModel,
    Embedder,
    Message,
    ModelBusy,
    ModelError,
    ToolCall,
    Usage,
)
from casedesk.llm.pricing import PRICES, neurons

# answerable: the documents have the answer. extra: more of the same, only for judging.
# unanswerable: they don't. not_known: they say that nobody could find out.
type Kind = Literal["answerable", "extra", "unanswerable", "not_known"]
KINDS: tuple[Kind, ...] = ("answerable", "unanswerable", "not_known")
VERDICTS = {"s": "supported", "p": "partly", "n": "not"}
JUDGED = 50


class NotKnown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    file: str
    page: int
    says: str  # for the person who reads the answers


class Asked(BaseModel):
    id: str
    kind: Kind
    question: str


class KeptQuote(BaseModel):
    document_sha: str
    page: int
    start: int
    end: int
    text: str


class KeptSentence(BaseModel):
    text: str
    quotes: list[KeptQuote]


class Kept(Asked):
    model: str
    status: Literal["answered", "not_found", "incomplete", "error"]
    sentences: list[KeptSentence]
    rejected: dict[str, int]
    neurons: float
    first_ms: int | None
    total_ms: int
    raw: str  # what the model wrote


def questions(gold: Path, not_known: Path) -> list[Asked]:
    """Two of every three final questions, so each document has its share, and all the others."""
    known = read_gold(gold)
    final = [q for q in known if q.set == "final"]
    asked = [
        Asked(id=q.id, kind="extra" if n % 3 == 2 else "answerable", question=q.question)
        for n, q in enumerate(final)
    ]
    asked += [
        Asked(id=q.id, kind="unanswerable", question=q.question)
        for q in known
        if q.set == "unanswerable"
    ]
    try:
        unknown = TypeAdapter(list[NotKnown]).validate_json(not_known.read_bytes())
    except (OSError, ValidationError) as error:
        raise BadGoldFile(f"{not_known}: {error}") from None
    return asked + [
        Asked(id=f"n{n}", kind="not_known", question=q.question) for n, q in enumerate(unknown, 1)
    ]


class Recorder:
    """Passes everything through, and remembers what the model wrote and what it cost."""

    def __init__(self, model: ChatModel) -> None:
        self._model = model
        self.name = f"{model.name} (measured)"  # so that no saved answer is reused
        self.text = ""
        self.usage: Usage | None = None

    async def stream(
        self, messages: Sequence[Message], max_tokens: int
    ) -> AsyncGenerator[str | Usage]:
        async with aclosing(self._model.stream(messages, max_tokens)) as pieces:
            async for piece in pieces:
                if isinstance(piece, Usage):
                    self.usage = piece
                else:
                    self.text += piece
                yield piece

    async def choose_tool(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, object]]
    ) -> tuple[ToolCall | None, Usage | None]:
        return await self._model.choose_tool(messages, tools)


async def ask(
    pool: Pool, embedder: Embedder, model: ChatModel, workspace_id: str, asked: Asked
) -> Kept:
    id = new_id()
    recorder = Recorder(count_for(model, id))
    started = time.perf_counter()

    def now() -> int:
        return round((time.perf_counter() - started) * 1000)

    first: int | None = None
    sentences: list[KeptSentence] = []
    status: Literal["answered", "not_found", "incomplete", "error"] = "error"
    rejected: dict[str, int] = {}
    nobody = Asker("eval", keep=timedelta(0))  # expired at once, so never shown or reused
    parts = answer(
        pool,
        count_for(embedder, id),
        recorder,
        workspace_id,
        nobody,
        asked.question,
        request_id=id,
    )
    try:
        async with aclosing(parts):
            async for part in parts:
                if isinstance(part, Shown):
                    first = first or now()
                    quotes = [
                        KeptQuote(
                            document_sha=q.document.sha256.hex(),
                            page=q.page,
                            start=q.start,
                            end=q.end,
                            text=q.text,
                        )
                        for q in part.quotes
                        if isinstance(q, Quote)  # no hub was given, so all of them
                    ]
                    sentences.append(KeptSentence(text=part.text, quotes=quotes))
                elif isinstance(part, Finished):
                    status, rejected = part.status, part.rejected
    except (ModelBusy, BudgetExceeded):
        raise
    except ModelError:
        pass  # kept as an error: a model that fails often is a worse choice
    cost = 0.0
    if recorder.usage and (recorder.usage.neurons is not None or model.name in PRICES):
        cost = neurons(model.name, recorder.usage)
    return Kept(
        **asked.model_dump(),
        model=model.name,
        status=status,
        sentences=sentences,
        rejected=rejected,
        neurons=cost,
        first_ms=first,
        total_ms=now(),
        raw=recorder.text,
    )


def _file(folder: Path, model: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{model.rpartition('/')[2]}.jsonl"


def read_kept(file: Path) -> list[Kept]:
    if not file.exists():
        return []
    try:
        return [Kept.model_validate_json(line) for line in file.read_text("utf-8").splitlines()]
    except ValidationError as error:
        raise BadGoldFile(f"{file}: {error}") from None


async def run(
    pool: Pool,
    embedder: Embedder,
    model: ChatModel,
    workspace_id: str,
    asked: Sequence[Asked],
    folder: Path,
    *,
    most_neurons: float,
) -> bool:
    """Asks what is still missing for this model. False if it had to stop before the end."""
    file = _file(folder, model.name)
    done = {kept.id for kept in read_kept(file)}
    spent = 0.0
    for question in asked:
        if question.id in done:
            continue
        if spent >= most_neurons:
            print(f"stopped after {spent:.0f} neurons; run it again to go on")
            return False
        try:
            kept = await ask(pool, embedder, model, workspace_id, question)
        except (ModelBusy, BudgetExceeded):
            print("stopped: the model is busy or the day's allowance is used up")
            return False
        spent += kept.neurons
        with file.open("a", encoding="utf-8", newline="\n") as out:
            out.write(kept.model_dump_json() + "\n")
        print(f"{model.name}  {kept.id}  {kept.status}, {len(kept.sentences)} sentences")
    print(f"{model.name}: finished, {spent:.0f} neurons")
    return True


def _finds_a_marked_place(kept: Kept, gold: Question) -> bool:
    return any(
        quote.document_sha == span.document_sha
        and quote.start < span.end
        and span.start < quote.end
        for sentence in kept.sentences
        for quote in sentence.quotes
        for span in gold.spans
    )


def _of(part: int, whole: int) -> str:
    return f"{part} of {whole}"


def summary(kept: Sequence[Kept], gold: Mapping[str, Question]) -> dict[str, str]:
    """One model's column in the table."""
    by_kind = {kind: [k for k in kept if k.kind == kind] for kind in KINDS}
    known = by_kind["answerable"]
    every = [k for kind in KINDS for k in by_kind[kind]]
    shown = sum(len(k.sentences) for k in every)
    rejected: Counter[str] = Counter()
    for k in every:
        rejected.update(k.rejected)
    first = [k.first_ms for k in every if k.first_ms is not None]
    return {
        "Answerable: answered": _of(sum(bool(k.sentences) for k in known), len(known)),
        "Answerable: quotes a marked place": _of(
            sum(_finds_a_marked_place(k, gold[k.id]) for k in known), len(known)
        ),
        "Unanswerable: refused": _of(
            sum(k.status == "not_found" for k in by_kind["unanswerable"]),
            len(by_kind["unanswerable"]),
        ),
        "Not known: says something (read them)": _of(
            sum(bool(k.sentences) for k in by_kind["not_known"]), len(by_kind["not_known"])
        ),
        "Lines that passed the check": _of(shown, shown + rejected.total()),
        "Lines refused, by reason": ", ".join(f"{r} {n}" for r, n in rejected.most_common()) or "-",
        "Failed or cut off": _of(
            sum(k.status in ("error", "incomplete") for k in every), len(every)
        ),
        "Neurons per question": f"{sum(k.neurons for k in every) / len(every):.0f}"
        if every
        else "-",
        "Median time to first sentence": f"{median(first) / 1000:.1f} s" if first else "-",
        "Median time to the end": f"{median(k.total_ms for k in every) / 1000:.1f} s"
        if every
        else "-",
    }


def report(folder: Path, gold: Path) -> str:
    """A table with a column for each model that has a file."""
    known = {question.id: question for question in read_gold(gold)}
    models = [kept for file in sorted(folder.glob("*.jsonl")) if (kept := read_kept(file))]
    if not models:
        return f"no answers in {folder} yet"
    columns = [summary(kept, known) for kept in models]
    names = [kept[0].model.rpartition("/")[2] for kept in models]
    lines = ["| | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    lines += [f"| {row} | " + " | ".join(c[row] for c in columns) + " |" for row in columns[0]]
    return "\n".join(lines)


def to_judge(kept: Sequence[Kept]) -> list[tuple[Kept, int]]:
    """Sentences spread evenly over all the answers, in order, so nobody picks the nice ones."""
    every = [(k, n) for k in kept for n in range(len(k.sentences))]
    if len(every) <= JUDGED:
        return every
    return [every[i * len(every) // JUDGED] for i in range(JUDGED)]


class Judge:
    """Shows a sentence with its quotes in place, and asks a person if they support it."""

    def __init__(
        self,
        sources: Sequence[Source],
        kept: Sequence[Kept],
        file: Path,
        *,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        self._texts = {source.sha256: source.text for source in sources}
        self._names = {source.sha256: source.name for source in sources}
        self._wanted = to_judge(kept)
        self._file = file
        self._ask = ask
        self._say = say

    def run(self) -> None:
        verdicts = self._read()
        try:
            for number, (kept, n) in enumerate(self._wanted, 1):
                if (kept.id, n + 1) in verdicts:
                    continue
                self._show(number, kept, kept.sentences[n])
                verdict = self._verdict()
                verdicts[kept.id, n + 1] = verdict
                self._append(kept.id, n + 1, verdict)
        except (EOFError, KeyboardInterrupt):
            self._say("\nStopped. What you judged is saved; run it again to go on.")
        counts = Counter(verdicts.values())
        done = sum(counts.values())
        self._say(
            f"\nJudged {done} of {len(self._wanted)}: "
            + ", ".join(f"{verdict} {counts[verdict]}" for verdict in VERDICTS.values())
        )

    def _show(self, number: int, kept: Kept, sentence: KeptSentence) -> None:
        self._say(f"\n{'=' * 70}\n{number} of {len(self._wanted)}    Question: {kept.question}")
        for quote in sentence.quotes:
            text = self._texts.get(quote.document_sha, "")
            if text[quote.start : quote.end] != quote.text:
                raise BadGoldFile("a quote is no longer where it was: load the same documents")
            before = text[max(0, quote.start - 300) : quote.start]
            after = text[quote.end : quote.end + 200]
            self._say(f"\n--- {self._names[quote.document_sha]}, page {quote.page} ---")
            self._say(f"...{before}[[{quote.text}]]{after}...")
        self._say(f"\nSENTENCE: {sentence.text}\n")

    def _verdict(self) -> str:
        while True:
            typed = self._ask("Do the words in [[ ]] support it? s = yes, p = partly, n = no: ")
            if verdict := VERDICTS.get(typed.strip().lower()):
                return verdict

    def _read(self) -> dict[tuple[str, int], str]:
        if not self._file.exists():
            return {}
        with self._file.open(encoding="utf-8", newline="") as rows:
            return {(r["question"], int(r["sentence"])): r["verdict"] for r in csv.DictReader(rows)}

    def _append(self, id: str, sentence: int, verdict: str) -> None:
        is_new = not self._file.exists()
        with self._file.open("a", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            if is_new:
                writer.writerow(["question", "sentence", "verdict"])
            writer.writerow([id, sentence, verdict])
