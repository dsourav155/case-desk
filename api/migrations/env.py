import os

import psycopg
from alembic import context
from sqlalchemy import create_engine, pool, text

# Tests pass the address in; everywhere else it comes from the environment.
url = context.config.attributes.get("url") or os.environ["MIGRATION_DATABASE_URL"]
engine = create_engine(
    "postgresql+psycopg://", creator=lambda: psycopg.connect(url), poolclass=pool.NullPool
)

with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        # Two servers may start at once. The second waits here, then finds nothing left to do.
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('casedesk_migrations'))"))
        current = context.get_context().get_current_revision()
        newest = context.get_head_revision()
        # An older release starts again after a newer one: migrations only add, so it can still run.
        if not (current and isinstance(newest, str) and current > newest):
            context.run_migrations()
