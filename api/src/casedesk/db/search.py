"""Search by words and by meaning, joined into one list."""

import asyncio
import logging
from dataclasses import asdict, dataclass

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.core.fusion import merge
from casedesk.db.repo import Match, Passage, for_workspace
from casedesk.llm.client import Embedder, ModelError

type Pool = AsyncConnectionPool[AsyncConnection]

log = logging.getLogger(__name__)

FROM_EACH = 50


@dataclass(frozen=True, slots=True)
class Results:
    passages: list[Match]
    degraded: bool  # found by words alone, because the question could not be embedded


async def search(
    pool: Pool,
    embedder: Embedder,
    workspace_id: str,
    question: str,
    *,
    limit: int = 10,
    seconds: float = 5,
) -> Results:
    """The best passages first. `seconds` is how long the model may take."""
    vector: list[float] | None = None
    try:
        async with asyncio.timeout(seconds):
            [vector], _ = await embedder.embed([question])
    except (ModelError, TimeoutError):
        log.warning("search_without_meaning", exc_info=True, extra={"workspace_id": workspace_id})
    # Taken only now: a slow model must not keep a connection from others.
    async with pool.connection() as connection:
        repo = for_workspace(connection, workspace_id)
        by_words = await repo.search_by_words(question, FROM_EACH)
        by_meaning = await repo.search_by_meaning(vector, FROM_EACH) if vector else []
    found: dict[str, Passage] = {passage.id: passage for passage in [*by_words, *by_meaning]}
    merged = merge([passage.id for passage in by_words], [passage.id for passage in by_meaning])
    passages = [Match(**{**asdict(found[id]), "score": score}) for id, score in merged[:limit]]
    return Results(passages, degraded=vector is None)
