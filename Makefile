# Sprinter — one entry point for everything. Run `make help`.
# Python lives in server/ (uv), TypeScript in web/ (npm workspaces).

SHELL := /bin/bash
.DEFAULT_GOAL := help

FEED_DIR  := data/raw/gtfs-nl
FIXTURES  := data/fixtures/timetables

.PHONY: help setup lint format typecheck test verify check fixtures codegen codegen-check

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

setup: ## Install pinned Python and Node dependencies
	cd server && uv sync --locked
	cd web && npm ci

lint: ## Lint + format check (ruff, eslint, prettier)
	cd server && uv run ruff check . && uv run ruff format --check .
	cd web && npm run lint

format: ## Auto-format Python and TypeScript
	cd server && uv run ruff format . && uv run ruff check --fix .
	cd web && npm run format

typecheck: ## Static types (mypy --strict, tsc strict)
	cd server && uv run mypy
	cd web && npm run typecheck

test: ## Unit + property tests with coverage gates
	cd server && uv run pytest --cov
	cd web && npm run test:coverage

verify: ## Golden / negative / baseline verification (the correctness oracle)
	cd web && node verify/src/cli.ts

codegen: ## Regenerate JSON Schema, TS types and the contract sample from the Python contracts
	cd server && uv run python -m sprinter_contracts.export && uv run python -m sprinter_data.snapshot.sample
	cd web && node contracts/scripts/codegen.ts

codegen-check: ## Fail if generated contract files are out of date
	cd server && uv run python -m sprinter_contracts.export --check
	cd web && node contracts/scripts/codegen.ts --check

check: lint typecheck codegen-check test verify ## Everything CI runs

fixtures: ## Rebuild the frozen timetable fixtures from a downloaded GTFS-NL zip (see data/fixtures/timetables/README.md)
	@test -f "$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip" || { echo "download the source feed first (see README)"; exit 1; }
	cd server && uv run python -m sprinter_data.gtfs.subset --source ../$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip \
	  --out-dir ../$(FIXTURES)/tt2026_20261211 --dates 20261211,20261212 --route-types 1,2 --workdir ../data/raw
	cd server && uv run python -m sprinter_data.gtfs.subset --source ../$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip \
	  --out-dir ../$(FIXTURES)/tt2027_20261214 --dates 20261214,20261215 --route-types 1,2 --workdir ../data/raw
