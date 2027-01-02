.DEFAULT_GOAL := help
.PHONY: help setup lint typecheck test attack attack-model live check check-image audit eval eval-answers api web client setup-web check-web e2e audit-web live-db live-sample smoke openapi tokens db-up db-down migrate
UV := uv --directory api
WEB := pnpm --dir web
URL ?= https://case-desk-xi.vercel.app
MIGRATION_DATABASE_URL ?= postgresql://migrator:migrator@127.0.0.1:5433/casedesk

help: ## List targets
	@grep -E '^[a-zA-Z0-9_%-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install the exact locked dependencies and turn on the commit hook
	$(UV) sync --frozen
	git config core.hooksPath .githooks

lint: ## Lint and format check (Ruff)
	$(UV) run --frozen ruff check .
	$(UV) run --frozen ruff format --check .

typecheck: ## Type check (mypy strict)
	$(UV) run --frozen mypy

db-up: ## Start the local database and wait until it is ready
	docker compose up -d --wait postgres

db-down: ## Stop the local database (data kept)
	docker compose down

migrate: ## Bring the local database up to date
	@MIGRATION_DATABASE_URL='$(MIGRATION_DATABASE_URL)' $(UV) run --frozen alembic upgrade head

api: ## Run the API on port 8000 (needs .env, make db-up and make migrate)
	uv run --project api --frozen --env-file .env casedesk serve

web: ## Run the web app on port 3000 (needs web/.env.local, make setup-web and make migrate)
	$(WEB) dev

openapi: ## Save the API description to api/openapi.json (run it after changing a route)
	@$(UV) run --frozen casedesk openapi > api/openapi.json.new && mv api/openapi.json.new api/openapi.json

client: ## Write the web app's API client again (run it after make openapi)
	$(WEB) client

tokens: ## Stand-in for sign-in, to try the API by hand (this computer only)
	$(UV) run --frozen python tests/key_server.py

test: ## All tests (needs make db-up)
	$(UV) run --frozen pytest

test-p%: ## Tests for one part, e.g. make test-p0
	$(UV) run --frozen pytest -k test_p$*_

attack: ## Orders hidden in documents, live items and questions, and proof that deleting deletes (needs make db-up)
	$(UV) run --frozen pytest -v tests/attack tests/integration/test_p6_delete.py

attack-model: ## The same attacks on the real model in .env (costs about 500 neurons)
	uv run --project api --frozen --env-file .env pytest api/tests/live/test_p8_attack_model.py -m live -s

live: ## Is the real hub usable and safe with our key? (needs CASE_HUB_URL and CASE_HUB_KEY in .env)
	uv run --project api --frozen --env-file .env pytest api/tests/live/test_p8_live.py -m live

check: ## Everything that must pass before a commit (needs make db-up)
	@./scripts/check.sh

check-image: ## Build the image for the live server, start it on an empty database and check it (needs make db-up)
	@./scripts/check-image.sh

live-db: ## Set up the live database, or check it (see docs/runbook.md)
	@uv run --project api --frozen casedesk live-db .env.live

live-sample: ## Load the sample case into the live database (see docs/runbook.md)
	@./scripts/live-sample.sh $(ID)

smoke: ## Does the live app work? Needs no password, costs one question (URL=https://… for another one)
	@uv run --project api --frozen casedesk smoke "$(URL)"

setup-web: ## Install the web app's exact locked dependencies
	$(WEB) install --frozen-lockfile

check-web: ## Everything that must pass in the web app (needs make setup and make db-up)
	$(WEB) lint
	$(WEB) typecheck
	$(WEB) test
	$(WEB) test:built

e2e: ## The whole path in a real browser, with a stand-in model (needs make setup and make db-up)
	$(WEB) exec playwright install --only-shell chromium
	$(WEB) test:e2e

audit-web: ## Known vulnerabilities in the web app's dependencies
	$(WEB) audit

eval: ## How good search is on the tuning questions (needs no account or database)
	uv run --project api --frozen casedesk eval

eval-answers: ## Which model answers best, from the saved answers (needs no account or database)
	uv run --project api --frozen casedesk answers

audit: ## Known vulnerabilities in dependencies, and secrets anywhere in the git history
	@list=$$(mktemp) && trap 'rm -f "$$list"' EXIT && \
	$(UV) export --frozen --no-emit-project --quiet --output-file "$$list" >/dev/null && \
	uvx pip-audit@2.10.1 --requirement "$$list" --require-hashes --disable-pip
	gitleaks git . --redact --no-banner --verbose
