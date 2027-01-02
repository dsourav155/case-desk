"""Commands for the person who runs the app. Settings come from the environment."""

import argparse
import asyncio
import hashlib
import os
import sys
from collections.abc import AsyncIterator
from contextlib import aclosing
from itertools import batched
from pathlib import Path
from typing import Annotated

from psycopg import AsyncConnection, OperationalError
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from casedesk.answer.service import Asker, Finished, Quote, Shown, answer
from casedesk.config import Settings, load_settings
from casedesk.core.ids import new_id
from casedesk.core.metrics import Place
from casedesk.db.pool import open_pool
from casedesk.db.repo import Document, for_workspace
from casedesk.db.usage import Meter, count_for
from casedesk.db.workspaces import create_workspace, set_hub, workspace_exists
from casedesk.evals import answers
from casedesk.evals.gold import WANTED, BadGoldFile, NotMeasurable, read_gold
from casedesk.evals.label import Labeller, Reviewer, Source
from casedesk.http.search import Question
from casedesk.intake.extract import Extractor, FileRefused
from casedesk.intake.upload import FileInfo, Uploader
from casedesk.intake.worker import Worker
from casedesk.llm.chat import open_chat
from casedesk.llm.client import ChatModel, Embedder, ModelError
from casedesk.llm.embed import open_embedder
from casedesk.log import setup_logging

type Pool = AsyncConnectionPool[AsyncConnection]

WAIT_SECONDS = 60


class Problem(Exception):
    """Something the person can fix. Shown without a traceback."""


class Listed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str = Field(pattern=r"^[^/\\]+$")
    name: str
    source_url: str = Field(pattern=r"^https://")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credit: str
    documents: Annotated[list[Listed], Field(min_length=1)]


def read_manifest(folder: Path) -> list[Listed]:
    """The listed documents, once every file is known to be there and unchanged."""
    path = folder / "manifest.json"
    try:
        documents = Manifest.model_validate_json(path.read_bytes()).documents
    except (OSError, ValidationError) as error:
        raise Problem(f"{path}: {error}") from None
    problems = []
    for listed in documents:
        file = folder / listed.file
        if not file.is_file():
            problems.append(f"{listed.file} is missing. Download it from {listed.source_url}")
        elif hashlib.sha256(file.read_bytes()).hexdigest() != listed.sha256:
            problems.append(
                f"{listed.file} is not the listed version. Download it from {listed.source_url}"
            )
    if problems:
        raise Problem("\n".join(problems))
    return documents


async def _whole(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def _finish(pool: Pool, worker: Worker, workspace_id: str, document: Document) -> Document:
    """Works until the document is done, by this worker or by the live app's."""
    waited = 0.0  # only while someone else has it; our own work may take minutes
    while document.status == "processing":
        if not await worker.run_once():
            if waited >= WAIT_SECONDS:
                raise TimeoutError
            await asyncio.sleep(0.2)
            waited += 0.2
        async with pool.connection() as connection:
            found = await for_workspace(connection, workspace_id).get_document(document.id)
        if found is None:
            raise Problem("the document was deleted meanwhile")
        document = found
    return document


async def ingest(
    pool: Pool, embedder: Embedder, settings: Settings, folder: Path, workspace_id: str
) -> bool:
    """Loads the listed documents. False if one of them could not be loaded."""
    documents = read_manifest(folder)
    async with pool.connection() as connection:
        if not await workspace_exists(connection, workspace_id):
            raise Problem(f"there is no workspace {workspace_id}")
    extractor = Extractor(max_pages=settings.max_pages)
    uploader = Uploader(pool, extractor, max_bytes=settings.max_file_mb * 2**20)
    worker = Worker(pool, embedder, app_cap=settings.app_daily_neurons)
    all_ready = True
    for listed in documents:
        info = FileInfo(name=listed.name, source_url=listed.source_url)
        try:
            document, is_new = await uploader.add(
                workspace_id, "cli", info, _whole((folder / listed.file).read_bytes())
            )
            document = await _finish(pool, worker, workspace_id, document)
        except FileRefused as refused:
            print(f"{listed.file}: refused, {refused.code}", file=sys.stderr)
            all_ready = False
            continue
        except TimeoutError:
            print(f"{listed.file}: not ready yet, run this again later", file=sys.stderr)
            all_ready = False
            continue
        pages = f"{document.page_count} page{'' if document.page_count == 1 else 's'}"
        print(f"{listed.file}: {document.status}, {pages}{'' if is_new else ' (already there)'}")
        all_ready = all_ready and document.status == "ready"
    return all_ready


async def read_sources(pool: Pool, workspace_id: str) -> list[Source]:
    """The text of every ready document, oldest first."""
    async with pool.connection() as connection:
        repo = for_workspace(connection, workspace_id)
        documents = [d for d in reversed(await repo.list_documents()) if d.status == "ready"]
        if not documents:
            raise Problem(f"there are no documents in workspace {workspace_id}")
        return [Source(d.sha256.hex(), d.name, await repo.list_pages(d.id)) for d in documents]


async def save_vectors(
    pool: Pool, embedder: Embedder, model: str, workspace_id: str, gold: Path, file: Path
) -> None:
    from casedesk.evals import compare  # needs numpy, which the live app doesn't have

    questions = [question.question for question in read_gold(gold) if question.parts]
    async with pool.connection() as connection:
        repo = for_workspace(connection, workspace_id)
        passages = await repo.list_vectors()
        numbers = {passage.id: number for number, passage in enumerate(passages)}
        lists = {
            name: {q: [numbers[p.id] for p in await find(q, compare.SHOWN)] for q in questions}
            for name, find in (("built-in", repo.search_built_in), ("words", repo.search_by_words))
        }
    vectors = [passage.embedding for passage in passages if passage.embedding is not None]
    if not passages or len(vectors) != len(passages):
        raise Problem(f"workspace {workspace_id} has no documents, or passages without a vector")
    if not questions:
        raise Problem(f"{gold} has no questions with an answer")
    asked: list[list[float]] = []
    for batch in batched(questions, 32, strict=False):
        asked += (await embedder.embed(batch))[0]
    places = [Place(p.sha256.hex(), p.start_offset, p.end_offset) for p in passages]
    saved = compare.Vectors(model, places, vectors, dict(zip(questions, asked, strict=True)), lists)
    compare.save(file, saved)
    print(f"{file}: {len(places)} passages and {len(questions)} questions")


def read_questions(file: Path) -> list[str]:
    questions = TypeAdapter(Annotated[list[Question], Field(min_length=1)])
    try:
        return questions.validate_json(file.read_bytes())
    except (OSError, ValidationError) as error:
        raise Problem(f"{file}: {error}") from None


async def seed_samples(
    pool: Pool,
    embedder: Embedder,
    model: ChatModel,
    file: Path,
    no_answer: Path | None,
    workspace_id: str,
) -> bool:
    """Answers the suggested questions ahead of time. False if one didn't end as it should."""
    questions = [(question, "answered") for question in read_questions(file)]
    if no_answer:
        questions += [(question, "not_found") for question in read_questions(no_answer)]
    async with pool.connection() as connection:
        if not await workspace_exists(connection, workspace_id):
            raise Problem(f"there is no workspace {workspace_id}")
    good = []
    for question, wanted in questions:
        print(f"\n{question}")
        sample = Asker("cli", keep=None)
        id = new_id()
        ours = count_for(embedder, id), count_for(model, id)
        parts = answer(pool, *ours, workspace_id, sample, question, request_id=id)
        try:
            async with aclosing(parts):
                async for part in parts:
                    if isinstance(part, Shown):
                        print(f"  {part.text}")
                        for quote in part.quotes:
                            words = " ".join(quote.text.split())
                            if isinstance(quote, Quote):  # always, because no hub was given
                                print(f'      "{words}" ({quote.document.name}, page {quote.page})')
                    elif isinstance(part, Finished):
                        end = part
        except ModelError as error:
            print(f"{question}: {type(error).__name__}", file=sys.stderr)
            continue
        if end.status != wanted or end.degraded or end.answer_id is None:
            problem = "not saved" if end.answer_id is None else end.status
            why = "searched without meaning" if end.degraded else problem
            print(f"{question}: {why}", file=sys.stderr)
            continue
        good.append(end.answer_id)
        if wanted == "not_found":
            print("  no answer, as it should be")
        print("  (reused)" if end.cached else f"  (written by {model.name})")
    async with pool.connection() as connection:
        await for_workspace(connection, workspace_id).remove_samples(keep=good)
    return len(good) == len(questions)


async def run(args: argparse.Namespace, settings: Settings) -> bool:
    async with open_pool(settings.database_url.get_secret_value()) as pool:
        # For the commands that use a model. What they use counts like anyone's.
        meter = Meter(
            pool, settings.app_daily_neurons, getattr(args, "workspace", ""), "cli", new_id()
        )
        if args.command == "ingest":
            async with open_embedder(settings) as embedder:
                return await ingest(pool, embedder, settings, args.folder, args.workspace)
        if args.command == "seed-samples":
            async with open_embedder(settings) as embedder, open_chat(settings) as model:
                return await seed_samples(
                    pool,
                    meter.embedder(embedder),
                    meter.chat(model),
                    args.file,
                    args.no_answer,
                    args.workspace,
                )
        if args.command == "answers":
            if settings.llm_provider == "fake" or settings.embed_provider == "fake":
                raise Problem("a fake model is set, so the numbers would mean nothing")
            asked = answers.questions(args.file, args.not_known)
            wanted = [q for q in asked if q.kind != "extra" or args.extra]
            async with open_embedder(settings) as embedder, open_chat(settings) as model:
                finished = await answers.run(
                    pool,
                    meter.embedder(embedder),
                    meter.chat(model),
                    args.workspace,
                    wanted,
                    args.results,
                    most_neurons=args.neurons,
                )
            print("\n" + answers.report(args.results, args.file))
            return finished
        if args.command == "judge":
            import readline

            kept = answers.read_kept(args.answers)
            if not kept:
                raise Problem(f"there are no answers in {args.answers}")
            judged = args.answers.with_suffix(".judged.csv")
            answers.Judge(await read_sources(pool, args.workspace), kept, judged).run()
            return True
        if args.command == "vectors":
            if settings.embed_provider == "fake":
                raise Problem("CASE_EMBED_PROVIDER is fake, so the numbers would mean nothing")
            async with open_embedder(settings) as embedder:
                await save_vectors(
                    pool,
                    meter.embedder(embedder),
                    settings.embed_model,
                    args.workspace,
                    args.file,
                    args.vectors,
                )
            return True
        if args.command in ("label", "review", "worst"):
            import readline  # noqa: F401  (lets the arrow keys work while typing)

            sources = await read_sources(pool, args.workspace)
            if args.command == "worst":
                from casedesk.evals import causes, compare  # need numpy

                misses = causes.worst(read_gold(args.file), compare.load(args.vectors), args.count)
                causes.Sorter(sources, misses, args.causes).run()
            elif args.command == "label":
                Labeller(sources, args.file, args.set).run()
            else:
                Reviewer(sources, args.file, args.drafts).run()
            return True
        async with pool.connection() as connection:
            if args.action == "live":
                if not await set_hub(connection, args.workspace, enabled=args.switch == "on"):
                    raise Problem("there is no such workspace")
                return True
            print(
                await create_workspace(
                    connection, args.name, is_sample=args.sample, owner=args.owner
                )
            )
        return True


def set_up_live(file: Path, api: Path) -> bool:
    """Asks for the address the first time. Later it only checks."""
    from getpass import getpass

    from casedesk import live_db

    if not file.exists():
        owner = getpass("The database address from the host (it stays hidden): ").strip()
        try:
            live_db.set_up(owner, file, api)
        except ValueError as error:
            raise Problem(str(error)) from None
        print(f"ok      tables and passwords made, addresses saved in {file}")
    wrong = live_db.check(live_db.Addresses.read(file))
    for problem in wrong:
        print(f"FAILED  {problem}", file=sys.stderr)
    if not wrong:
        print("ok      both services can sign in, and each reaches only its own tables")
    return not wrong


def serve(settings: Settings, host: str, port: int) -> None:
    import uvicorn

    from casedesk.http.app import create_app

    setup_logging(settings.log_level, sys.stdout)
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        log_config=None,  # ours, which can't show private text
        access_log=False,  # it would show whole addresses
        server_header=False,
        proxy_headers=False,
        timeout_graceful_shutdown=20,
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="casedesk", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    workspace = commands.add_parser("workspace", help="manage workspaces")
    actions = workspace.add_subparsers(dest="action", required=True)
    live = actions.add_parser("live", help="let the assistant read live items from the hub, or not")
    live.add_argument("workspace", metavar="ID")
    live.add_argument("switch", choices=["on", "off"])
    create = actions.add_parser("create", help="create a workspace and print its id")
    create.add_argument("name")
    create.add_argument("--owner", metavar="USER_ID")
    create.add_argument("--sample", action="store_true", help="open to every signed-in visitor")
    load = commands.add_parser("ingest", help="load the documents listed in a manifest.json")
    load.add_argument("folder", type=Path)
    load.add_argument("--workspace", required=True, metavar="ID")
    seed = commands.add_parser("seed-samples", help="answer the suggested questions in advance")
    seed.add_argument("--workspace", required=True, metavar="ID")
    seed.add_argument("--file", type=Path, default=Path("samples/questions.json"))
    seed.add_argument("--no-answer", type=Path, help="questions the documents don't answer")
    label = commands.add_parser("label", help="write questions and mark where their answers are")
    label.add_argument("--workspace", required=True, metavar="ID")
    label.add_argument("--set", required=True, choices=list(WANTED))
    review = commands.add_parser("review", help="check drafted questions before they count")
    review.add_argument("--workspace", required=True, metavar="ID")
    review.add_argument("--drafts", type=Path, default=Path("eval/drafts.jsonl"))
    vectors = commands.add_parser("vectors", help="save vectors and word results for eval")
    vectors.add_argument("--workspace", required=True, metavar="ID")
    score = commands.add_parser("eval", help="compare ways of searching, from the saved file")
    score.add_argument("--results", type=Path, default=Path("eval/results"))
    score.add_argument("--set", choices=["tune", "final"], default="tune")
    worst = commands.add_parser("worst", help="read the worst results and note why")
    worst.add_argument("--workspace", required=True, metavar="ID")
    worst.add_argument("--count", type=int, default=20)
    worst.add_argument("--causes", type=Path, default=Path("eval/results/causes.csv"))
    whole = commands.add_parser("answers", help="compare models on whole answers")
    whole.add_argument(
        "--workspace", metavar="ID", help="ask what is missing; without it, only show"
    )
    whole.add_argument("--not-known", type=Path, default=Path("eval/not-known.json"))
    whole.add_argument("--results", type=Path, default=Path("eval/results/answers"))
    whole.add_argument("--extra", action="store_true", help="also the questions only for judging")
    whole.add_argument("--neurons", type=float, default=4000, help="stop after spending this many")
    judge = commands.add_parser("judge", help="say whether the quotes support the sentences")
    judge.add_argument("--workspace", required=True, metavar="ID")
    judge.add_argument("answers", type=Path, help="one model's file")
    for command in (label, review, vectors, score, worst, whole):
        command.add_argument("--file", type=Path, default=Path("eval/gold.jsonl"))
    for command in (vectors, score, worst):
        command.add_argument("--vectors", type=Path, default=Path("eval/vectors.npz"))
    web = commands.add_parser("serve", help="run the API")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8000)
    live_db = commands.add_parser("live-db", help="set up the live database, or check it")
    live_db.add_argument("file", type=Path, help="where its addresses are kept")
    live_db.add_argument("--api", type=Path, default=Path("api"), help="the folder of migrations")
    visit = commands.add_parser("smoke", help="does the live app work? (costs one question)")
    visit.add_argument("address", help="of the web app")
    commands.add_parser("openapi", help="print the API description")
    args = parser.parse_args()

    try:
        if args.command == "eval":
            from casedesk.evals.compare import report  # needs numpy

            report(args.file, args.vectors, args.set, args.results)
            return
        if args.command == "answers" and not args.workspace:
            print(answers.report(args.results, args.file))
            return
        if args.command == "openapi":
            from casedesk.http.app import description

            print(description(), end="")
            return
        if args.command == "smoke":
            import httpx2

            from casedesk import smoke

            with httpx2.Client(timeout=60) as client:
                sys.exit(0 if smoke.run(args.address, client) else 1)
        if args.command == "live-db":
            sys.exit(0 if set_up_live(args.file, args.api) else 1)
        settings = load_settings(os.environ)
        if args.command == "serve":
            serve(settings, args.host, args.port)
            return
        setup_logging("warning", sys.stderr)
        succeeded = asyncio.run(run(args, settings))
    except (Problem, BadGoldFile, NotMeasurable, ValidationError) as problem:
        sys.exit(str(problem))
    except OperationalError as error:
        sys.exit(f"the database could not be used ({type(error).__name__})")
    sys.exit(0 if succeeded else 1)


if __name__ == "__main__":
    main()
