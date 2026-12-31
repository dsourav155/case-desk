"""The web app's own tables: people, their sessions, and the keys that sign tokens."""

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    # The names are the ones Better Auth looks for. A test compares these tables with what
    # the installed version expects. Only the web role can reach them.
    op.execute("""
        CREATE TABLE auth."user" (
            id text PRIMARY KEY,
            name text NOT NULL,
            email text NOT NULL UNIQUE,
            "emailVerified" boolean NOT NULL,
            image text,
            "createdAt" timestamptz NOT NULL DEFAULT now(),
            "updatedAt" timestamptz NOT NULL DEFAULT now(),
            "isAnonymous" boolean
        );
        -- "ipAddress" and "userAgent" always stay empty, and so do an account's tokens.
        CREATE TABLE auth.session (
            id text PRIMARY KEY,
            "expiresAt" timestamptz NOT NULL,
            token text NOT NULL UNIQUE,
            "createdAt" timestamptz NOT NULL DEFAULT now(),
            "updatedAt" timestamptz NOT NULL,
            "ipAddress" text,
            "userAgent" text,
            "userId" text NOT NULL REFERENCES auth."user" ON DELETE CASCADE
        );
        CREATE INDEX ON auth.session ("userId");
        CREATE TABLE auth.account (
            id text PRIMARY KEY,
            "accountId" text NOT NULL,
            "providerId" text NOT NULL,
            "userId" text NOT NULL REFERENCES auth."user" ON DELETE CASCADE,
            "accessToken" text,
            "refreshToken" text,
            "idToken" text,
            "accessTokenExpiresAt" timestamptz,
            "refreshTokenExpiresAt" timestamptz,
            scope text,
            password text,
            "createdAt" timestamptz NOT NULL DEFAULT now(),
            "updatedAt" timestamptz NOT NULL
        );
        CREATE INDEX ON auth.account ("userId");
        CREATE TABLE auth.verification (
            id text PRIMARY KEY,
            identifier text NOT NULL,
            value text NOT NULL,
            "expiresAt" timestamptz NOT NULL,
            "createdAt" timestamptz NOT NULL DEFAULT now(),
            "updatedAt" timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ON auth.verification (identifier);
        CREATE TABLE auth.jwks (
            id text PRIMARY KEY,
            "publicKey" text NOT NULL,
            "privateKey" text NOT NULL,
            "createdAt" timestamptz NOT NULL,
            "expiresAt" timestamptz,
            alg text,
            crv text
        );
        -- Or Postgres keeps samples of names and addresses after their rows are deleted.
        ALTER TABLE auth."user" ALTER name SET STATISTICS 0, ALTER email SET STATISTICS 0,
            ALTER image SET STATISTICS 0;
    """)
