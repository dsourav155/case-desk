.DEFAULT_GOAL := help
.PHONY: help setup lint typecheck test check db-up db-down migrate
UV := uv --directory api
MIGRATION_DATABASE_URL ?= postgresql://migrator:migrator@127.0.0.1:5433/casedesk

help: ## List targets
	@grep -E '^[a-zA-Z0-9_%-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install the exact locked dependencies
	$(UV) sync --frozen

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

test: ## All tests (needs make db-up)
	$(UV) run --frozen pytest

test-p%: ## Tests for one part, e.g. make test-p0
	$(UV) run --frozen pytest -k test_p$*_

check: ## Everything that must pass before a commit (needs make db-up)
	@./scripts/check.sh
