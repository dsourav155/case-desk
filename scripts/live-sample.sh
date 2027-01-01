#!/usr/bin/env bash
# Loads the sample case into the live database: reports, live news, and answers written in advance.
# Model settings come from .env, the database from .env.live. If it stops halfway, run it again
# with the id it printed.
set -euo pipefail
cd "$(dirname "$0")/.."

live() { uv run --project api --frozen --env-file .env --env-file .env.live casedesk "$@"; }

id=${1:-}
if [[ -z "$id" ]]; then
	id=$(live workspace create "Sample case: three aviation accidents" --sample)
fi
echo "sample case: $id"
live ingest samples --workspace "$id"
live workspace live "$id" on
live seed-samples --workspace "$id" --no-answer samples/no-answer.json
