"""Queries for one workspace's rows. `for_workspace` is the only way to get them.

Every query filters by the workspace, so an id from another workspace finds nothing. To read, use
`app.current_documents` and `app.current_answers`: they leave out what has expired.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from types import EllipsisType
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import class_row, dict_row

from casedesk.core.ids import new_id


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


@dataclass(frozen=True, slots=True)
class SavedQuote:
    document_id: str
    page: int
    start_offset: int
    end_offset: int
    text: str

    @property
    def place(self) -> tuple[object, ...]:
        """For the columns document_id to fetched_at. The table allows one kind or the other."""
        return self.document_id, self.page, self.start_offset, self.end_offset, None, None, None


@dataclass(frozen=True, slots=True)
class SavedLiveQuote:
    title: str
    url: str
    fetched_at: datetime
    text: str

    @property
    def place(self) -> tuple[object, ...]:
        return None, None, None, None, self.title, self.url, self.fetched_at


@dataclass(frozen=True, slots=True)
class SavedSentence:
    text: str
    quotes: tuple[SavedQuote | SavedLiveQuote, ...]


@dataclass(frozen=True, slots=True)
class SavedAnswer(Answer):
    sentences: list[SavedSentence]
    document_ids: list[str]  # all that the model was given, cited or not


@dataclass(frozen=True, slots=True)
class SavedStep:
    number: int
    tool: str
    outcome: str
    duration_ms: int
    result_bytes: int


@dataclass(frozen=True, slots=True)
class Allowance:
    used: int  # neurons, today
    limit: int
    resets_at: datetime


@dataclass(frozen=True, slots=True)
class Times:
    median_ms: int
    p95_ms: int


@dataclass(frozen=True, slots=True)
class Totals:
    calls: int
    answers: int
    input_tokens: int
    output_tokens: int
    list_price_usd: Decimal
    first_sentence: Times | None
    whole_answer: Times | None


@dataclass(frozen=True, slots=True)
class NewAnswer:
    id: str
    user_id: str
    question: str
    status: str
    model: str
    sentences: Sequence[SavedSentence]
    document_ids: Sequence[str]  # all that the model was given, cited or not
    cache_key: bytes | None  # None: never reused
    keep: timedelta | None  # None: a sample, kept until it is replaced
    mode: str = "documents"
    steps: Sequence[SavedStep] = ()


@dataclass(frozen=True, slots=True)
class AuditEntry:
    id: int
    actor: str
    action: str
    target: str
    result: str
    request_id: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Member:
    user_id: str
    role: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Invite:
    id: str
    role: str
    expires_at: datetime
    created_at: datetime


class LastOwner(Exception):
    """Removing this member would leave the workspace without an owner."""


# One statement, so an answer that is being deleted is read whole or not at all.
_SAVED_ANSWER = """
    SELECT a.id, a.mode, a.question, a.status, a.created_at,
        (SELECT coalesce(jsonb_agg(jsonb_build_object('text', s.text, 'quotes',
            (SELECT jsonb_agg(jsonb_build_object('document_id', c.document_id, 'page', c.page,
                'start_offset', c.start_offset, 'end_offset', c.end_offset, 'text', c.quote,
                'title', c.live_title, 'url', c.live_url, 'fetched_at', c.fetched_at)
                ORDER BY c.id)
            FROM app.citations c WHERE c.answer_id = a.id AND c.ordinal = s.ordinal)
        ) ORDER BY s.ordinal), '[]')
        FROM app.answer_sentences s WHERE s.answer_id = a.id) AS sentences,
        ARRAY(SELECT document_id FROM app.answer_documents WHERE answer_id = a.id
            ORDER BY document_id) AS document_ids
    FROM app.current_answers a WHERE a.workspace_id = %(workspace)s
"""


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
                " created_at FROM app.current_documents WHERE workspace_id = %s AND sha256 = %s",
                (self._workspace_id, sha256),
            )
            return await cursor.fetchone()

    async def get_document(self, document_id: str) -> Document | None:
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.current_documents WHERE workspace_id = %s AND id = %s",
                (self._workspace_id, document_id),
            )
            return await cursor.fetchone()

    async def get_documents(self, document_ids: Sequence[str]) -> list[Document]:
        """Those that exist, in no particular order."""
        async with self._connection.cursor(row_factory=class_row(Document)) as cursor:
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.current_documents WHERE workspace_id = %s AND id = ANY(%s)",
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
                " created_at FROM app.current_documents WHERE workspace_id = %(workspace)s"
                " AND (%(time)s::timestamptz IS NULL OR (created_at, id) < (%(time)s, %(id)s))"
                " ORDER BY created_at DESC, id DESC LIMIT %(limit)s",
                {"workspace": self._workspace_id, "time": time, "id": id, "limit": limit},
            )
            return await cursor.fetchall()

    async def count_characters(self) -> int:
        """Of all its documents."""
        found = await self._connection.execute(
            "SELECT coalesce(sum(char_count), 0) FROM app.current_documents WHERE workspace_id = %s",
            (self._workspace_id,),
        )
        row = await found.fetchone()
        return int(row[0]) if row else 0

    async def delete_document(
        self, document_id: str, *, expired_only: bool = False
    ) -> Document | None:
        """Deletes it with everything made from it. None if there is no such document.

        With `expired_only`, also None if it may still be read.

        The only way a document is ever deleted.
        """
        async with (
            self._connection.transaction(),
            self._connection.cursor(row_factory=class_row(Document)) as cursor,
        ):
            # Locked first, as in save_answer and save_passages. Whatever is being saved from it
            # is either finished, and deleted below, or will find the document gone.
            await cursor.execute(
                "SELECT id, name, source_url, sha256, mime, page_count, char_count, status, error_code,"
                " created_at FROM app.documents d WHERE workspace_id = %s AND id = %s"
                " AND NOT (%s AND EXISTS (SELECT FROM app.current_documents c WHERE c.id = d.id))"
                " FOR UPDATE",
                (self._workspace_id, document_id, expired_only),
            )
            document = await cursor.fetchone()
            if document is None:
                return None
            # Every answer whose model was given the document, even if it didn't quote it: the
            # wording may come from there. In a fixed order, because another document that is
            # being deleted may share them.
            await self._connection.execute(
                "DELETE FROM app.answers WHERE id IN (SELECT a.id FROM app.answers a"
                " JOIN app.answer_documents d ON d.answer_id = a.id"
                " WHERE a.workspace_id = %s AND d.document_id = %s ORDER BY a.id FOR UPDATE OF a)",
                (self._workspace_id, document_id),
            )
            # Its pages, passages and their words go with it.
            await self._connection.execute(
                "DELETE FROM app.documents WHERE workspace_id = %s AND id = %s",
                (self._workspace_id, document_id),
            )
            await self._connection.execute(
                "UPDATE app.workspaces SET content_version = content_version + 1 WHERE id = %s",
                (self._workspace_id,),
            )
            return document

    async def get_page(self, document_id: str, number: int) -> Page | None:
        async with self._connection.cursor(row_factory=class_row(Page)) as cursor:
            await cursor.execute(
                "SELECT p.number, p.start_offset, p.text FROM app.pages p"
                " JOIN app.current_documents d ON d.id = p.document_id"
                " WHERE d.workspace_id = %s AND d.id = %s AND p.number = %s",
                (self._workspace_id, document_id, number),
            )
            return await cursor.fetchone()

    async def list_pages(self, document_id: str) -> list[Page]:
        async with self._connection.cursor(row_factory=class_row(Page)) as cursor:
            await cursor.execute(
                "SELECT p.number, p.start_offset, p.text FROM app.pages p"
                " JOIN app.current_documents d ON d.id = p.document_id"
                " WHERE d.workspace_id = %s AND d.id = %s ORDER BY p.number",
                (self._workspace_id, document_id),
            )
            return await cursor.fetchall()

    async def get_page_starts(self, passage_ids: Sequence[str]) -> dict[str, list[tuple[int, int]]]:
        """For passages that run over onto another page: where each new page starts, and its number."""
        cursor = await self._connection.execute(
            "SELECT p.id, g.start_offset, g.number FROM app.passages p"
            " JOIN app.current_documents d ON d.id = p.document_id"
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
        """The passages closest to the vector, nearest first. Only from ready documents.

        Every passage of the workspace is compared, so none is missed. The vector index would be
        faster for huge workspaces, but it covers all of them together and can lose passages,
        above all when many are identical.
        """
        async with self._connection.cursor(row_factory=class_row(Passage)) as cursor:
            # MATERIALIZED keeps Postgres from using that index. Never prepared: a stored plan
            # would be the same for small and huge workspaces.
            await cursor.execute(
                "WITH searchable AS MATERIALIZED ("
                "  SELECT p.id, p.document_id, p.page, p.start_offset, p.end_offset, p.text,"
                "   p.embedding <=> %(vector)s::vector AS distance"
                "  FROM app.passages p"
                "  JOIN app.current_documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                "  WHERE p.workspace_id = %(workspace)s AND d.status = 'ready'"
                "  AND p.embedding IS NOT NULL"
                ") SELECT id, document_id, page, start_offset, end_offset, text FROM searchable"
                " ORDER BY distance, id LIMIT %(limit)s",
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
                "  JOIN app.current_documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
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
                " JOIN app.current_documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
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
                " JOIN app.current_documents d ON d.workspace_id = p.workspace_id AND d.id = p.document_id"
                " WHERE p.workspace_id = %s AND d.status = 'ready'"
                " ORDER BY d.sha256, p.ordinal",
                (self._workspace_id,),
            )
            return await cursor.fetchall()

    async def get_content_version(self) -> int:
        """Goes up whenever a document becomes ready or is deleted."""
        cursor = await self._connection.execute(
            "SELECT content_version FROM app.workspaces WHERE id = %s", (self._workspace_id,)
        )
        row = await cursor.fetchone()
        return row[0] if row else 0

    async def save_answer(self, answer: NewAnswer) -> bool:
        """Saves all of it. False, and nothing saved, if a supplied document is gone or expired."""
        async with self._connection.transaction():
            # Locked first, in a fixed order: a deletion either finds this answer or stops it.
            documents = await self._connection.execute(
                "SELECT id FROM app.documents d WHERE workspace_id = %s AND id = ANY(%s)"
                " AND EXISTS (SELECT FROM app.current_documents c WHERE c.id = d.id)"
                " ORDER BY id FOR KEY SHARE",
                (self._workspace_id, list(answer.document_ids)),
            )
            if documents.rowcount < len(set(answer.document_ids)):
                return False
            await self._connection.execute(
                "INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status,"
                " cache_key, is_sample, model, expires_at) VALUES (%s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, coalesce(now() + %s::interval, 'infinity'))",
                (
                    answer.id,
                    self._workspace_id,
                    answer.user_id,
                    answer.mode,
                    answer.question,
                    answer.status,
                    answer.cache_key,
                    answer.keep is None,
                    answer.model,
                    answer.keep,
                ),
            )
            quotes = [(n, q) for n, s in enumerate(answer.sentences, 1) for q in s.quotes]
            ids = sorted(new_id() for _ in quotes)  # so that sorting by id keeps their order
            async with self._connection.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO app.answer_sentences (answer_id, ordinal, text)"
                    " VALUES (%s, %s, %s)",
                    [(answer.id, n, s.text) for n, s in enumerate(answer.sentences, 1)],
                )
                await cursor.executemany(
                    "INSERT INTO app.citations (id, answer_id, ordinal, quote, document_id, page,"
                    " start_offset, end_offset, live_title, live_url, fetched_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (id, answer.id, n, q.text, *q.place)
                        for id, (n, q) in zip(ids, quotes, strict=True)
                    ],
                )
                await cursor.executemany(
                    "INSERT INTO app.answer_documents (answer_id, document_id) VALUES (%s, %s)",
                    [(answer.id, id) for id in sorted(set(answer.document_ids))],
                )
                await cursor.executemany(
                    "INSERT INTO app.assistant_steps (answer_id, number, tool, outcome,"
                    " duration_ms, result_bytes) VALUES (%s, %s, %s, %s, %s, %s)",
                    [
                        (answer.id, s.number, s.tool, s.outcome, s.duration_ms, s.result_bytes)
                        for s in answer.steps
                    ],
                )
            return True

    async def find_reusable(self, cache_key: bytes) -> SavedAnswer | None:
        """Anyone's answer in this workspace. Copy it for the asker, and never show whose it was."""
        return await self._find_answer(
            " AND a.cache_key = %(key)s ORDER BY a.is_sample DESC, a.created_at DESC LIMIT 1",
            {"key": cache_key},
        )

    async def has_sample(self, cache_key: bytes) -> bool:
        cursor = await self._connection.execute(
            "SELECT 1 FROM app.current_answers"
            " WHERE workspace_id = %s AND cache_key = %s AND is_sample LIMIT 1",
            (self._workspace_id, cache_key),
        )
        return await cursor.fetchone() is not None

    async def get_answer(self, user_id: str, answer_id: str) -> SavedAnswer | None:
        """Only the person who asked can see an answer, and only until it expires."""
        return await self._find_answer(
            " AND a.user_id = %(user)s AND a.id = %(id)s", {"user": user_id, "id": answer_id}
        )

    @staticmethod
    def _saved_quote(row: dict[str, Any]) -> SavedQuote | SavedLiveQuote:
        if row["document_id"] is None:
            fetched_at = datetime.fromisoformat(row["fetched_at"])
            return SavedLiveQuote(row["title"], row["url"], fetched_at, row["text"])
        return SavedQuote(
            row["document_id"], row["page"], row["start_offset"], row["end_offset"], row["text"]
        )

    async def _find_answer(self, which: str, values: dict[str, object]) -> SavedAnswer | None:
        async with self._connection.cursor(row_factory=dict_row) as cursor:
            await cursor.execute(
                _SAVED_ANSWER + which,  # both parts are fixed text
                {"workspace": self._workspace_id, **values},
            )
            row: dict[str, Any] | None = await cursor.fetchone()
        if row is None:
            return None
        sentences = [
            SavedSentence(s["text"], tuple(map(self._saved_quote, s["quotes"])))
            for s in row.pop("sentences")
        ]
        return SavedAnswer(**row, sentences=sentences)

    async def list_answers(
        self,
        user_id: str,
        *,
        before: tuple[datetime, str] | None = None,
        limit: int | None = None,
    ) -> list[Answer]:
        """The person's own unexpired answers, newest first. `before` is the last one seen."""
        time, id = before or (None, None)
        async with self._connection.cursor(row_factory=class_row(Answer)) as cursor:
            await cursor.execute(
                "SELECT id, mode, question, status, created_at FROM app.current_answers"
                " WHERE workspace_id = %(workspace)s AND user_id = %(user)s"
                " AND (%(time)s::timestamptz IS NULL OR (created_at, id) < (%(time)s, %(id)s))"
                " ORDER BY created_at DESC, id DESC LIMIT %(limit)s",
                {
                    "workspace": self._workspace_id,
                    "user": user_id,
                    "time": time,
                    "id": id,
                    "limit": limit,
                },
            )
            return await cursor.fetchall()

    async def set_retention(
        self, *, documents: int | None | EllipsisType = ..., answers: int | None = None
    ) -> tuple[int | None, int]:
        """In days. For documents, None is for ever. What isn't given stays as it is."""
        cursor = await self._connection.execute(
            "UPDATE app.workspaces SET"
            " retention_days = CASE WHEN %s THEN %s ELSE retention_days END,"
            " answer_retention_days = coalesce(%s, answer_retention_days),"
            # Documents may disappear from searches, or come back.
            " content_version = content_version + 1"
            " WHERE id = %s RETURNING retention_days, answer_retention_days",
            (
                documents is not ...,
                None if documents is ... else documents,
                answers,
                self._workspace_id,
            ),
        )
        [(for_documents, for_answers)] = await cursor.fetchall()
        return for_documents, for_answers

    async def list_members(self) -> list[Member]:
        async with self._connection.cursor(row_factory=class_row(Member)) as cursor:
            await cursor.execute(
                "SELECT user_id, role, created_at FROM app.memberships WHERE workspace_id = %s"
                " ORDER BY created_at, user_id",
                (self._workspace_id,),
            )
            return await cursor.fetchall()

    async def remove_member(self, user_id: str) -> Member | None:
        """None if there is no such member. Raises LastOwner, and changes nothing."""
        async with (
            self._connection.transaction(),
            self._connection.cursor(row_factory=class_row(Member)) as cursor,
        ):
            # Locked, so two owners who remove each other at the same moment take turns.
            owners = await self._connection.execute(
                "SELECT user_id FROM app.memberships WHERE workspace_id = %s AND role = 'owner'"
                " ORDER BY user_id FOR UPDATE",
                (self._workspace_id,),
            )
            if await owners.fetchall() == [(user_id,)]:
                raise LastOwner
            await cursor.execute(
                "DELETE FROM app.memberships WHERE workspace_id = %s AND user_id = %s"
                " RETURNING user_id, role, created_at",
                (self._workspace_id, user_id),
            )
            return await cursor.fetchone()

    async def add_invite(self, id: str, token_hash: bytes, lasts: timedelta) -> Invite:
        async with self._connection.cursor(row_factory=class_row(Invite)) as cursor:
            await cursor.execute(
                "INSERT INTO app.invites (id, workspace_id, token_hash, role, expires_at)"
                " VALUES (%s, %s, %s, 'viewer', now() + %s)"
                " RETURNING id, role, expires_at, created_at",
                (id, self._workspace_id, token_hash, lasts),
            )
            [invite] = await cursor.fetchall()
            return invite

    async def list_invites(self) -> list[Invite]:
        """Those that can still be used, newest first."""
        async with self._connection.cursor(row_factory=class_row(Invite)) as cursor:
            await cursor.execute(
                "SELECT id, role, expires_at, created_at FROM app.invites"
                " WHERE workspace_id = %s AND used_at IS NULL AND expires_at > now()"
                " ORDER BY id DESC",
                (self._workspace_id,),
            )
            return await cursor.fetchall()

    async def cancel_invite(self, id: str) -> Invite | None:
        """None if it can't be used anyway."""
        async with self._connection.cursor(row_factory=class_row(Invite)) as cursor:
            await cursor.execute(
                "DELETE FROM app.invites WHERE workspace_id = %s AND id = %s"
                " AND used_at IS NULL AND expires_at > now()"
                " RETURNING id, role, expires_at, created_at",
                (self._workspace_id, id),
            )
            return await cursor.fetchone()

    async def list_audit(self, *, before: int | None = None, limit: int) -> list[AuditEntry]:
        """Newest first. `before` is the id of the last one already seen."""
        async with self._connection.cursor(row_factory=class_row(AuditEntry)) as cursor:
            await cursor.execute(
                "SELECT id, actor, action, target, result, request_id, created_at"
                " FROM app.audit_log WHERE workspace_id = %(workspace)s"
                " AND (%(before)s::bigint IS NULL OR id < %(before)s)"
                " ORDER BY id DESC LIMIT %(limit)s",
                {"workspace": self._workspace_id, "before": before, "limit": limit},
            )
            return await cursor.fetchall()

    async def get_allowance(self) -> Allowance:
        """Today's, which ends at 00:00 UTC."""
        found = await self._connection.execute(
            "SELECT coalesce(u.neurons, 0), w.daily_neurons,"
            " (t.day + 1)::timestamp AT TIME ZONE 'utc'"
            " FROM app.workspaces w"
            " CROSS JOIN (SELECT (now() AT TIME ZONE 'utc')::date AS day) t"
            " LEFT JOIN app.usage_days u ON u.scope = w.id AND u.day = t.day"
            " WHERE w.id = %s",
            (self._workspace_id,),
        )
        row = await found.fetchone()
        if row is None:
            raise LookupError("the workspace is gone")
        return Allowance(*row)

    async def get_usage(self, days: int) -> Totals | None:
        """None if no model was called. Times leave out answers that broke off."""
        found = await self._connection.execute(
            "WITH calls AS (SELECT * FROM app.usage_events WHERE workspace_id = %s"
            "   AND created_at > now() - make_interval(days => %s)),"
            " finished AS (SELECT max(a.first_sentence_ms) AS first_ms,"
            "   1000 * extract(epoch FROM max(c.created_at)"
            "     - min(c.created_at - make_interval(secs => c.latency_ms / 1000.0))) AS whole_ms"
            "   FROM calls a JOIN calls c USING (request_id)"
            "   WHERE a.kind = 'answer' AND a.output_tokens > 0 GROUP BY request_id),"
            " times AS (SELECT"
            "   percentile_cont(ARRAY[0.5, 0.95]) WITHIN GROUP (ORDER BY first_ms) AS first,"
            "   percentile_cont(ARRAY[0.5, 0.95]) WITHIN GROUP (ORDER BY whole_ms) AS whole"
            "   FROM finished)"
            " SELECT count(*), count(*) FILTER (WHERE kind = 'answer'), sum(input_tokens),"
            " sum(output_tokens), sum(list_price_usd), (SELECT first FROM times),"
            " (SELECT whole FROM times) FROM calls",
            (self._workspace_id, days),
        )
        row = await found.fetchone()
        if row is None or not row[0]:
            return None
        *counts, first, whole = row
        both = [
            Times(round(t[0]), round(t[1])) if t and t[0] is not None else None
            for t in (first, whole)
        ]
        return Totals(*counts, *both)

    async def note_first_sentence(self, request_id: str, after_ms: int) -> None:
        """How long the asker waited for it. The call itself is written down by its meter."""
        await self._connection.execute(
            "UPDATE app.usage_events SET first_sentence_ms = %s"
            " WHERE workspace_id = %s AND request_id = %s AND kind = 'answer'",
            (after_ms, self._workspace_id, request_id),
        )

    async def remove_samples(self, keep: Sequence[str]) -> None:
        """Deletes the workspace's sample answers, except the ones listed."""
        await self._connection.execute(
            "DELETE FROM app.answers WHERE workspace_id = %s AND is_sample AND id <> ALL(%s)",
            (self._workspace_id, list(keep)),
        )


def for_workspace(connection: AsyncConnection, workspace_id: str) -> Repo:
    return Repo(connection, workspace_id)
