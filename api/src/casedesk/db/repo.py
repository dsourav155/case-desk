"""Queries for one workspace's rows. `for_workspace` is the only way to get them.

Every query filters by the workspace, so an id from another workspace finds nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection
from psycopg.rows import class_row


@dataclass(frozen=True, slots=True)
class NewDocument:
    id: str
    name: str
    source_url: str | None
    sha256: bytes
    mime: str
    char_count: int
    uploaded_by: str


@dataclass(frozen=True, slots=True)
class Page:
    number: int
    start_offset: int
    text: str


@dataclass(frozen=True, slots=True)
class NewPassage:
    id: str
    ordinal: int
    page: int  # where it starts
    start_offset: int
    end_offset: int
    text: str
    embedding: list[float] | None = None  # without one, meaning search can't find the passage


@dataclass(frozen=True, slots=True)
class Passage:
    id: str
    document_id: str
    page: int
    start_offset: int
    end_offset: int
    text: str


@dataclass(frozen=True, slots=True)
class Match(Passage):
    score: float


@dataclass(frozen=True, slots=True)
class PassageVector:
    id: str
    sha256: bytes  # of the document
    start_offset: int
    end_offset: int
    embedding: list[float] | None


@dataclass(frozen=True, slots=True)
class Document:
    id: str
    name: str
    source_url: str | None
    sha256: bytes
    mime: str
    page_count: int
    char_count: int
    status: str
    error_code: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Answer:
    id: str
    mode: str
    question: str
    status: str
    created_at: datetime


class Repo:
    def __init__(self, connection: AsyncConnection, workspace_id: str) -> None:
        self._connection = connection
        self._workspace_id = workspace_id

    async def add_document(self, document: NewDocument, pages: Sequence[Page]) -> bool:
        """Saves the document with all its pages. False if the workspace already has the file."""
        async with self._connection.transaction():
            added = await self._connection.execute(
                "INSERT INTO app.documents (id, workspace_id, name, source_url, sha256, mime,"
                " page_count, char_count, status, uploaded_by)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'processing', %s)"
                " ON CONFLICT (workspace_id, sha256) DO NOTHING",
                (
                    document.id,
                    self._workspace_id,
                    document.name,
                    document.source_url,
                    document.sha256,
                    document.mime,
                    len(pages),
                    document.char_count,
                    document.uploaded_by,
                ),
            )
            if not added.rowcount:
                return False
            async with self._connection.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO app.pages (document_id, number, start_offset, text)"
                    " VALUES (%s, %s, %s, %s)",
                    [(document.id, page.number, page.start_offset, page.text) for page in pages],
                )
            return True

    async def find_document(self, sha256: bytes) -> Document | None:
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.documents WHERE workspace_id = %s AND sha256 = %s",
                (self._workspace_id, sha256),
            )
            return await cursor.fetchone()

    async def get_document(self, document_id: str) -> Document | None:
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.documents WHERE workspace_id = %s AND id = %s",
                (self._workspace_id, document_id),
            )
            return await cursor.fetchone()

    async def get_documents(self, document_ids: Sequence[str]) -> list[Document]:
        """Those that exist, in no particular order."""
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.documents WHERE workspace_id = %s AND id = ANY(%s)",
                (self._workspace_id, list(document_ids)),
            )
            return await cursor.fetchall()

    async def list_documents(
        self, *, before: tuple[datetime, str] | None = None, limit: int | None = None
    ) -> list[Document]:
        """Newest first. `before` is the time and id of the last one already seen."""
        time, id = before or (None, None)
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.documents WHERE workspace_id = %(workspace)s"
                " AND (%(time)s::timestamptz IS NULL OR (created_at, id) < (%(time)s, %(id)s))"
                " ORDER BY created_at DESC, id DESC LIMIT %(limit)s",
                {"workspace": self._workspace_id, "time": time, "id": id, "limit": limit},
            )
            return await cursor.fetchall()

    async def get_page(self, document_id: str, number: int) -> Page | None:
        async with self._connection.cursor(row_factory=class_row(Page)) as cursor:
            await cursor.execute(
                "SELECT p.number, p.start_offset, p.text FROM app.pages p"
                " JOIN app.documents d ON d.id = p.document_id"
                " WHERE d.workspace_id = %s AND d.id = %s AND p.number = %s",
                (self._workspace_id, document_id, number),
            )
            return await cursor.fetchone()

    async def list_pages(self, document_id: str) -> list[Page]:
        async with self._connection.cursor(row_factory=class_row(Page)) as cursor:
            await cursor.execute(
                "SELECT p.number, p.start_offset, p.text FROM app.pages p"
                " JOIN app.documents d ON d.id = p.document_id"
                " WHERE d.workspace_id = %s AND d.id = %s ORDER BY p.number",
                (self._workspace_id, document_id),
            )
            return await cursor.fetchall()

    async def get_page_starts(self, passage_ids: Sequence[str]) -> dict[str, list[tuple[int, int]]]:
        """For passages that run over onto another page: where each new page starts, and its number."""
        cursor = await self._connection.execute(
            "SELECT p.id, g.start_offset, g.number FROM app.passages p"
            " JOIN app.pages g ON g.document_id = p.document_id"
            " AND g.start_offset > p.start_offset AND g.start_offset < p.end_offset"
            " WHERE p.workspace_id = %s AND p.id = ANY(%s) ORDER BY g.start_offset",
            (self._workspace_id, list(passage_ids)),
        )
        starts: dict[str, list[tuple[int, int]]] = {}
        for passage_id, start, number in await cursor.fetchall():
            starts.setdefault(passage_id, []).append((start, number))
        return starts

    async def save_passages(
        self, document_id: str, attempt: int, passages: Sequence[NewPassage]
    ) -> bool:
        """Saves all passages and marks the document ready, or changes nothing.

        False if the document was deleted meanwhile, or if this is no longer the latest attempt.
        """
        async with self._connection.transaction():
            document = await self._connection.execute(
                "UPDATE app.documents SET status = 'ready', lease_until = NULL"
                " WHERE workspace_id = %s AND id = %s AND status = 'processing' AND attempts = %s",
                (self._workspace_id, document_id, attempt),
            )
            if not document.rowcount:
                return False
            async with self._connection.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page,"
                    " start_offset, end_offset, text, embedding, term_count)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector,"
                    " (SELECT coalesce(sum(cardinality(positions)), 0)"
                    " FROM unnest(to_tsvector('english', %s))))",
                    [
                        (
                            passage.id,
                            self._workspace_id,
                            document_id,
                            passage.ordinal,
                            passage.page,
                            passage.start_offset,
                            passage.end_offset,
                            passage.text,
                            None if passage.embedding is None else str(passage.embedding),
                            passage.text,
                        )
                        for passage in passages
                    ],
                )
            await self._connection.execute(
                "INSERT INTO app.passage_terms (workspace_id, term, passage_id, tf)"
                " SELECT p.workspace_id, word.lexeme, p.id, cardinality(word.positions)"
                " FROM app.passages p, unnest(to_tsvector('english', p.text)) word"
                " WHERE p.workspace_id = %s AND p.document_id = %s",
                (self._workspace_id, document_id),
            )
            await self._connection.execute(
                "UPDATE app.workspaces SET content_version = content_version + 1 WHERE id = %s",
                (self._workspace_id,),
            )
            return True

    async def search_by_meaning(self, vector: Sequence[float], limit: int) -> list[Passage]:
        """The passages closest to the vector, nearest first. Only from ready documents."""
        async with (
            self._connection.transaction(),
            self._connection.cursor(row_factory=class_row(Passage)) as cursor,
        ):
            # The vector index covers all workspaces and the filter runs after it. Without the
            # first setting, others' passages could use up the index's results and leave few here.
            await cursor.execute(
                "SELECT set_config('hnsw.iterative_scan', 'strict_order', true),"
                " set_config('hnsw.ef_search', '100', true)"
            )
            # Never prepared: a stored plan would be the same for small and huge workspaces.
            await cursor.execute(
                "SELECT id, document_id, page, start_offset, end_offset, text FROM ("
                "  SELECT p.*, p.embedding <=> %(vector)s::vector AS distance"
                "  FROM app.passages p"
                "  JOIN app.documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                "  WHERE p.workspace_id = %(workspace)s AND d.status = 'ready'"
                "  AND p.embedding IS NOT NULL"
                "  ORDER BY distance LIMIT %(limit)s"
                ") nearest ORDER BY distance, id",
                {"vector": str(list(vector)), "workspace": self._workspace_id, "limit": limit},
                prepare=False,
            )
            return await cursor.fetchall()

    async def search_by_words(self, question: str, limit: int) -> list[Match]:
        """The passages that share the most telling words with the question, best first.

        The formula is BM25, as in Lucene, with k1 = 1.2 and b = 0.75. How rare a word is and how
        long a passage usually is are worked out from this workspace's ready documents only.
        """
        async with self._connection.cursor(row_factory=class_row(Match)) as cursor:
            # Never prepared, for the same reason as the search by meaning.
            await cursor.execute(
                "WITH searchable AS ("
                "  SELECT p.* FROM app.passages p"
                "  JOIN app.documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                "  WHERE p.workspace_id = %(workspace)s AND d.status = 'ready'"
                "), totals AS ("
                "  SELECT count(*) AS passages, avg(term_count)::float8 AS length FROM searchable"
                "), found AS ("
                "  SELECT t.passage_id, t.tf, p.term_count,"
                "   count(*) OVER (PARTITION BY t.term) AS having_it"
                "  FROM unnest(to_tsvector('english', %(question)s)) asked"
                "  JOIN app.passage_terms t"
                "   ON t.workspace_id = %(workspace)s AND t.term = asked.lexeme"
                "  JOIN searchable p ON p.id = t.passage_id"
                "), best AS ("
                "  SELECT passage_id, sum("
                "   ln(1 + (passages - having_it + 0.5::float8) / (having_it + 0.5::float8))"
                "   * tf / (tf + 1.2::float8 * (0.25 + 0.75 * term_count / length))) AS score"
                "  FROM found, totals GROUP BY passage_id"
                "  ORDER BY score DESC, passage_id LIMIT %(limit)s"
                ") SELECT p.id, p.document_id, p.page, p.start_offset, p.end_offset, p.text, score"
                " FROM best JOIN app.passages p ON p.id = passage_id ORDER BY score DESC, p.id",
                {"question": question, "workspace": self._workspace_id, "limit": limit},
                prepare=False,
            )
            return await cursor.fetchall()

    async def search_built_in(self, question: str, limit: int) -> list[Passage]:
        """Postgres's own ranking, which doesn't know which words are rare. Only to compare with."""
        async with self._connection.cursor(row_factory=class_row(Passage)) as cursor:
            await cursor.execute(
                "WITH asked AS ("
                "  SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery AS words"
                "  FROM unnest(to_tsvector('english', %(question)s))"
                ") SELECT p.id, p.document_id, p.page, p.start_offset, p.end_offset, p.text"
                " FROM asked, app.passages p"
                " JOIN app.documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                " WHERE p.workspace_id = %(workspace)s AND d.status = 'ready'"
                " AND to_tsvector('english', p.text) @@ words"
                " ORDER BY ts_rank_cd(to_tsvector('english', p.text), words) DESC, p.id"
                " LIMIT %(limit)s",
                {"question": question, "workspace": self._workspace_id, "limit": limit},
            )
            return await cursor.fetchall()

    async def list_vectors(self) -> list[PassageVector]:
        """Every passage of the ready documents, in reading order."""
        async with self._connection.cursor(row_factory=class_row(PassageVector)) as cursor:
            await cursor.execute(
                "SELECT p.id, d.sha256, p.start_offset, p.end_offset, p.embedding::real[] AS embedding"
                " FROM app.passages p"
                " JOIN app.documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                " WHERE p.workspace_id = %s AND d.status = 'ready'"
                " ORDER BY d.sha256, p.ordinal",
                (self._workspace_id,),
            )
            return await cursor.fetchall()

    async def get_answer(self, user_id: str, answer_id: str) -> Answer | None:
        """Only the person who asked can see an answer, and only until it expires."""
        async with self._connection.cursor(row_factory=class_row(Answer)) as cursor:
            await cursor.execute(
                "SELECT id, mode, question, status, created_at FROM app.answers"
                " WHERE workspace_id = %s AND user_id = %s AND id = %s AND expires_at > now()",
                (self._workspace_id, user_id, answer_id),
            )
            return await cursor.fetchone()

    async def list_answers(self, user_id: str) -> list[Answer]:
        """The person's own unexpired answers, newest first."""
        async with self._connection.cursor(row_factory=class_row(Answer)) as cursor:
            await cursor.execute(
                "SELECT id, mode, question, status, created_at FROM app.answers"
                " WHERE workspace_id = %s AND user_id = %s AND expires_at > now()"
                " ORDER BY created_at DESC, id DESC",
                (self._workspace_id, user_id),
            )
            return await cursor.fetchall()


def for_workspace(connection: AsyncConnection, workspace_id: str) -> Repo:
    return Repo(connection, workspace_id)
