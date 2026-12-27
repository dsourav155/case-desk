.DEFAULT_GOAL := help
.PHONY: help setup lint typecheck test check
UV := uv --directory api

help: ## List targets
	@grep -E '^[a-zA-Z0-9_%-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install the exact locked dependencies
	$(UV) sync --frozen

lint: ## Lint and format check (Ruff)
	$(UV) run --frozen ruff check .
	$(UV) run --frozen ruff format --check .

typecheck: ## Type check (mypy strict)
	$(UV) run --frozen mypy

test: ## All tests
	$(UV) run --frozen pytest

test-p%: ## Tests for one part, e.g. make test-p0
	$(UV) run --frozen pytest -k test_p$*_

check: lint typecheck test ## Everything that must pass before a commit
