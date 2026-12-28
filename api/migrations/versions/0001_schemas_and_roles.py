"""Vector extension, one schema per service, and a role that can only use its own."""

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE EXTENSION IF NOT EXISTS vector;
        CREATE SCHEMA app;
        CREATE SCHEMA auth;

        -- Roles belong to the whole server, so another database may have made them already.
        -- They get no password here: nobody can sign in until one is set by hand.
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'api') THEN
                CREATE ROLE api LOGIN;
            END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'web') THEN
                CREATE ROLE web LOGIN;
            END IF;
        END $$;
        ALTER ROLE api SET statement_timeout = '5s';
        ALTER ROLE web SET statement_timeout = '5s';

        GRANT USAGE ON SCHEMA app TO api;
        GRANT USAGE ON SCHEMA auth TO web;
        -- Applies to every table that later migrations create.
        ALTER DEFAULT PRIVILEGES IN SCHEMA app
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO api;
        ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT USAGE ON SEQUENCES TO api;
        ALTER DEFAULT PRIVILEGES IN SCHEMA auth
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO web;
        ALTER DEFAULT PRIVILEGES IN SCHEMA auth GRANT USAGE ON SEQUENCES TO web;
    """)
