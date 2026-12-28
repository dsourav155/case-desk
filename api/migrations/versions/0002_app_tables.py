"""Tables for workspaces, documents, answers, usage and the audit log."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
        -- User ids have no foreign key anywhere: users live in the auth schema.
        CREATE TABLE app.workspaces (
            id text PRIMARY KEY,
            name text NOT NULL,
            is_sample boolean NOT NULL DEFAULT false,
            hub_enabled boolean NOT NULL DEFAULT false,
            daily_neurons int NOT NULL DEFAULT 2000 CHECK (daily_neurons >= 0),
            retention_days int CHECK (retention_days > 0),
            answer_retention_days int NOT NULL DEFAULT 30 CHECK (answer_retention_days > 0),
            content_version bigint NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE app.memberships (
            workspace_id text NOT NULL REFERENCES app.workspaces ON DELETE CASCADE,
            user_id text NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'viewer')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, user_id)
        );
        CREATE INDEX ON app.memberships (user_id);

        CREATE TABLE app.invites (
            id text PRIMARY KEY,
            workspace_id text NOT NULL REFERENCES app.workspaces ON DELETE CASCADE,
            token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
            role text NOT NULL CHECK (role = 'viewer'),
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ON app.invites (workspace_id);

        -- Made before documents on purpose. Deleting a workspace empties its tables in the order
        -- they were made, and a document can't go while an answer made from it remains.
        CREATE TABLE app.answers (
            id text PRIMARY KEY,
            workspace_id text NOT NULL REFERENCES app.workspaces ON DELETE CASCADE,
            user_id text NOT NULL,
            mode text NOT NULL CHECK (mode IN ('documents', 'assistant')),
            question text NOT NULL,
            status text NOT NULL CHECK (status IN ('answered', 'not_found', 'incomplete')),
            cache_key bytea,
            is_sample boolean NOT NULL DEFAULT false,
            model text NOT NULL,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ON app.answers (workspace_id, cache_key);
        CREATE INDEX ON app.answers (expires_at);

        CREATE TABLE app.documents (
            id text PRIMARY KEY,
            workspace_id text NOT NULL REFERENCES app.workspaces ON DELETE CASCADE,
            name text NOT NULL,
            source_url text CHECK (source_url LIKE 'https://%' AND length(source_url) <= 2000),
            sha256 bytea NOT NULL CHECK (octet_length(sha256) = 32),
            mime text NOT NULL CHECK (mime IN ('application/pdf', 'text/plain')),
            page_count int NOT NULL CHECK (page_count > 0),
            char_count int NOT NULL CHECK (char_count > 0),
            status text NOT NULL CHECK (status IN ('processing', 'ready', 'failed')),
            error_code text,
            attempts int NOT NULL DEFAULT 0,
            lease_until timestamptz,
            uploaded_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workspace_id, sha256),
            UNIQUE (workspace_id, id),
            CHECK (status <> 'failed' OR error_code IS NOT NULL)
        );
        CREATE INDEX ON app.documents (lease_until) WHERE status = 'processing';

        -- The document's text is its pages joined by one newline. Every position below is a
        -- character position in that text.
        CREATE TABLE app.pages (
            document_id text NOT NULL REFERENCES app.documents ON DELETE CASCADE,
            number int NOT NULL CHECK (number > 0),
            start_offset int NOT NULL CHECK (start_offset >= 0),
            text text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (document_id, number)
        );

        -- The two-column foreign keys make it impossible to file a passage, or its words, under
        -- a workspace other than its document's.
        CREATE TABLE app.passages (
            id text PRIMARY KEY,
            workspace_id text NOT NULL,
            document_id text NOT NULL,
            ordinal int NOT NULL CHECK (ordinal >= 0),
            page int NOT NULL CHECK (page > 0),
            start_offset int NOT NULL CHECK (start_offset >= 0),
            end_offset int NOT NULL,
            text text NOT NULL,
            embedding vector(1024),
            term_count int NOT NULL CHECK (term_count >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (document_id, ordinal),
            UNIQUE (workspace_id, id),
            CHECK (end_offset > start_offset),
            FOREIGN KEY (workspace_id, document_id)
                REFERENCES app.documents (workspace_id, id) ON DELETE CASCADE
        );
        CREATE INDEX ON app.passages (workspace_id, document_id);
        CREATE INDEX ON app.passages USING hnsw (embedding vector_cosine_ops);

        CREATE TABLE app.passage_terms (
            workspace_id text NOT NULL,
            term text NOT NULL,
            passage_id text NOT NULL,
            tf int NOT NULL CHECK (tf > 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, term, passage_id),
            FOREIGN KEY (workspace_id, passage_id)
                REFERENCES app.passages (workspace_id, id) ON DELETE CASCADE
        );
        CREATE INDEX ON app.passage_terms (passage_id, workspace_id);

        CREATE TABLE app.answer_sentences (
            answer_id text NOT NULL REFERENCES app.answers ON DELETE CASCADE,
            ordinal int NOT NULL CHECK (ordinal >= 0),
            text text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (answer_id, ordinal)
        );

        -- Points at a place in a document, or at a live record. Never both, never neither.
        CREATE TABLE app.citations (
            id text PRIMARY KEY,
            answer_id text NOT NULL,
            ordinal int NOT NULL,
            quote text NOT NULL,
            document_id text,
            start_offset int,
            end_offset int,
            page int,
            live_title text,
            live_url text CHECK (live_url LIKE 'https://%'),
            fetched_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (answer_id, ordinal) REFERENCES app.answer_sentences ON DELETE CASCADE,
            CHECK (
                (num_nulls(document_id, start_offset, end_offset, page) = 0
                    AND num_nonnulls(live_title, live_url, fetched_at) = 0)
                OR (num_nonnulls(document_id, start_offset, end_offset, page) = 0
                    AND num_nulls(live_title, live_url, fetched_at) = 0)
            )
        );
        CREATE INDEX ON app.citations (answer_id, ordinal);

        -- Every document the model was given, cited or not. No cascade from documents: a document
        -- can't be deleted while an answer that may repeat its text remains.
        CREATE TABLE app.answer_documents (
            answer_id text NOT NULL REFERENCES app.answers ON DELETE CASCADE,
            document_id text NOT NULL REFERENCES app.documents,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (answer_id, document_id)
        );
        CREATE INDEX ON app.answer_documents (document_id);

        CREATE TABLE app.assistant_steps (
            answer_id text NOT NULL REFERENCES app.answers ON DELETE CASCADE,
            number int NOT NULL CHECK (number > 0),
            tool text NOT NULL,
            outcome text NOT NULL,
            duration_ms int NOT NULL,
            result_bytes int NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (answer_id, number)
        );

        -- The last three hold ids and numbers only, so they outlive what they describe.
        CREATE TABLE app.usage_events (
            id text PRIMARY KEY,
            workspace_id text NOT NULL,
            user_id text NOT NULL,
            request_id text NOT NULL,
            kind text NOT NULL,
            model text NOT NULL,
            input_tokens int NOT NULL,
            output_tokens int NOT NULL,
            neurons int NOT NULL CHECK (neurons >= 0),
            list_price_usd numeric(12, 8) NOT NULL,
            latency_ms int NOT NULL,
            first_sentence_ms int,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE app.usage_days (
            scope text NOT NULL,
            day date NOT NULL,
            neurons int NOT NULL CHECK (neurons >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (scope, day)
        );

        CREATE TABLE app.audit_log (
            id bigserial PRIMARY KEY,
            workspace_id text NOT NULL,
            actor text NOT NULL,
            action text NOT NULL,
            target text NOT NULL,
            result text NOT NULL,
            request_id text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        REVOKE UPDATE, DELETE ON app.audit_log FROM api;

        -- A second lock, which also stops the role that owns the table.
        CREATE FUNCTION app.refuse_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only';
        END $$;
        CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON app.audit_log
            FOR EACH STATEMENT EXECUTE FUNCTION app.refuse_audit_change();
    """)
