#!/bin/sh
# Starts the live server: first the database is brought up to date, then the API runs.
set -eu

alembic upgrade head

# The API must not know the address of the role that may change tables.
unset MIGRATION_DATABASE_URL

# So that it can say which version it is. Render sets this by itself.
export CASE_COMMIT="${RENDER_GIT_COMMIT:-}"

# exec: the API takes this script's place, so it gets the signal to stop.
exec casedesk serve --host 0.0.0.0 --port "${PORT:-8000}"
