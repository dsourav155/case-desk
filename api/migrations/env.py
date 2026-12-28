import os

import psycopg
from alembic import context
from sqlalchemy import create_engine, pool

# Tests pass the address in; everywhere else it comes from the environment.
url = context.config.attributes.get("url") or os.environ["MIGRATION_DATABASE_URL"]
engine = create_engine(
    "postgresql+psycopg://", creator=lambda: psycopg.connect(url), poolclass=pool.NullPool
)

with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
