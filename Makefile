# Sprinter — one entry point for everything. Run `make help`.
# Python lives in server/ (uv), TypeScript in web/ (npm workspaces).

SHELL := /bin/bash
.DEFAULT_GOAL := help

FEED_DIR  := data/raw/gtfs-nl
FIXTURES  := data/fixtures/timetables
SNAPSHOTS := data/runtime/snapshots
RESOLVED  := data/runtime/verify/resolved-cases.json
# `make check` passes this to `make verify` as VERIFY_FLAGS. Only `verify-ts` reads VERIFY_FLAGS
# (its CLI accepts --allow-pending); the Python `verify` target takes no flags and always fails
# on a PENDING, FAIL or ERROR result, so this variable does not change `make check`.
CHECK_VERIFY_FLAGS ?=

.PHONY: help setup lint format typecheck test verify cases lookup check fixtures codegen codegen-check
.PHONY: osm-download stations station osm-survey

# ---- Setup, checks, verification, codegen, fixtures ---------------------------------------------
.PHONY: help setup lint format typecheck test verify verify-py verify-ts cases lookup check fixtures codegen codegen-check bench bench-py bench-ts engine-parity engine-parity-full test-py

help: ## Show this help
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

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

test: test-py ## Unit + property tests with coverage gates
	cd web && npm run test:coverage

# Coverage does not see inside numba-compiled code, so the example engine tests run a second time
# with the JIT off (the kernel as plain Python) and add to the same coverage data.
ENGINE_EXAMPLE_TESTS := tests/engine --ignore=tests/engine/test_properties.py --ignore=tests/engine/test_lines.py

test-py: ## Python tests; coverage ≥85 % overall, ≥90 % sprinter_engine, 100 % sprinter_engine/transfer
	cd server && uv run coverage erase
	cd server && uv run pytest --cov --cov-report= --cov-fail-under=0
	cd server && NUMBA_DISABLE_JIT=1 uv run pytest $(ENGINE_EXAMPLE_TESTS) --cov --cov-append --cov-report= --cov-fail-under=0
	cd server && uv run coverage report
	@cd server && printf 'sprinter_engine: ' && uv run coverage report --include='src/sprinter_engine/*' --fail-under=90 --format=total
	@cd server && printf 'sprinter_engine/transfer: ' && uv run coverage report --include='src/sprinter_engine/transfer/*' --fail-under=100 --format=total

verify: ## Golden / negative / baseline verification (the correctness oracle), on the Python engine
	cd server && uv run python -m sprinter_data.cases.resolve
	cd server && uv run python -m sprinter_data.verify --cases ../$(RESOLVED) --snapshots ../$(SNAPSHOTS) \
	  --recordings ../data/baseline-recordings

verify-py: verify ## Same as `make verify` (the Python engine)

verify-ts: ## The same verification on the TypeScript engine (the parity reference, D15)
	cd server && uv run python -m sprinter_data.cases.resolve
	cd web && node verify/src/cli.ts --cases ../$(RESOLVED) --snapshots ../$(SNAPSHOTS) \
	  --recordings ../data/baseline-recordings $(VERIFY_FLAGS)

cases: ## Check your golden/negative cases against their timetables (fast, while writing them)
	cd server && uv run python -m sprinter_data.cases.resolve --strict

lookup: ## Trains at a station: make lookup FIXTURE=tt2027_20261214 DATE=2026-12-14 STATION=rtd TIME=8:03
	@test -n "$(FIXTURE)" -a -n "$(DATE)" -a -n "$(STATION)" || { echo 'need FIXTURE, DATE and STATION'; exit 2; }
	cd server && uv run python -m sprinter_data.cases.lookup --fixture '$(FIXTURE)' --date '$(DATE)' \
	  --station '$(STATION)' $(if $(TIME),--time '$(TIME)') $(if $(TRAIN),--train '$(TRAIN)')

codegen: ## Regenerate JSON Schema, TS types and the contract sample from the Python contracts
	cd server && uv run python -m sprinter_contracts.export && uv run python -m sprinter_data.snapshot.sample
	cd web && node contracts/scripts/codegen.ts

codegen-check: ## Fail if generated contract files are out of date
	cd server && uv run python -m sprinter_contracts.export --check
	cd web && node contracts/scripts/codegen.ts --check

check: lint typecheck codegen-check test ## Everything CI runs
	$(MAKE) verify VERIFY_FLAGS=$(CHECK_VERIFY_FLAGS)
	$(MAKE) engine-parity

engine-parity: ## Python engine vs TypeScript engine on the same snapshots and queries (D15); SPRINTER_PARITY_SNAPSHOT=dir adds one
	cd server && uv run python -m sprinter_data.cases.resolve > /dev/null
	cd server && uv run python -m sprinter_data.parity

engine-parity-full: ## The same with 200 random networks (about 1.5 min; not in make check)
	cd server && uv run python -m sprinter_data.cases.resolve > /dev/null
	cd server && uv run python -m sprinter_data.parity --networks 200 --work ../data/runtime/parity-full

fixtures: ## Rebuild the frozen timetable fixtures from a downloaded GTFS-NL zip (see data/fixtures/timetables/README.md)
	@test -f "$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip" || { echo "download the source feed first (see README)"; exit 1; }
	cd server && uv run python -m sprinter_data.gtfs.subset --source ../$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip \
	  --out-dir ../$(FIXTURES)/tt2026_20261211 --dates 20261211,20261212 --route-types 1,2 --workdir ../data/raw
	cd server && uv run python -m sprinter_data.gtfs.subset --source ../$(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip \
	  --out-dir ../$(FIXTURES)/tt2027_20261214 --dates 20261214,20261215 --route-types 1,2 --workdir ../data/raw

# ---- Upstream data: NS API, delay model, realtime bindings, local servers ---------------------
# Targets that talk to upstream APIs read secrets from the server's .env. Point a worktree at the
# real file with SPRINTER_ENV_FILE=/path/to/.env (default: .env in the repo root).

.PHONY: ns-check verify-record delay-model

ns-check: ## Call NS departures/journey/trips once each; print statuses, rate-limit headers, field names
	cd server && uv run python -m sprinter_data.ns.check

verify-record: ## Record NS trips v3 answers for 50 seeded station pairs into data/baseline-recordings (needs the NS key)
	cd server && uv run python -m sprinter_data.ns.baseline

delay-model: ## Download the 3 latest complete Rijden de Treinen months (CC BY 4.0) and fit data/models/delay-model.json
	cd server && uv run python -m sprinter_data.delays.fit --download --months 3

.PHONY: proto
proto: ## Regenerate the committed GTFS-Realtime + OVapi protobuf bindings (dev only)
	cd server && uv run python -m sprinter_data.realtime.proto.generate

.PHONY: serve-api serve-worker
serve-api: ## Run the API locally on 127.0.0.1:8000 (reads SPRINTER_ENV_FILE / .env)
	cd server && uv run uvicorn --factory sprinter_api.app:create_app --host 127.0.0.1 --port 8000 --no-access-log

serve-worker: ## Run the realtime poller + nightly jobs locally (reads SPRINTER_ENV_FILE / .env)
	cd server && uv run python -m sprinter_worker.main

# ---- Docker: local testing (compose.local.yaml; production is compose.yaml alone) ---------------
.PHONY: local-up local-down local-logs
LOCAL_COMPOSE = docker compose -p sprinter-local -f compose.yaml -f compose.local.yaml

local-up: ## Build and run the containers on this machine only: http://localhost:8000 (uses .env)
	$(LOCAL_COMPOSE) up -d --build
	@echo "Open http://localhost:$${SPRINTER_LOCAL_PORT:-8000} and enter your device token under Settings."

local-down: ## Stop the local test containers (keeps their data; make local-down V=1 deletes it)
	$(LOCAL_COMPOSE) down $(if $(V),--volumes)

local-logs: ## Follow the local test containers' logs
	$(LOCAL_COMPOSE) logs -f

# ---- Station artefacts from OpenStreetMap -----------------------------------------------------
.PHONY: osm-download stations station osm-survey

osm-download: ## Download the Geofabrik Netherlands OSM extract once (~1.4 GB, data/raw/osm)
	cd server && uv run python -m sprinter_data.osm.download

stations: ## Station artefacts (data/stations) from OSM for all target complexes
	cd server && uv run python -m sprinter_data.osm.build

station: ## One station's artefact from OSM: make station STATION=rtd
	@test -n "$(STATION)" || { echo 'need STATION (NS code, e.g. rtd)'; exit 2; }
	cd server && uv run python -m sprinter_data.osm.build --stations '$(STATION)'

osm-survey: ## OSM coverage survey of the target complexes (Markdown on stdout; STATION= optional)
	cd server && uv run python -m sprinter_data.osm.survey $(if $(STATION),--stations '$(STATION)')

# ---- PWA ----------------------------------------------------------------------------------------
.PHONY: app e2e

app: ## Build the PWA into web/app/dist
	cd web && npm run build

e2e: ## Browser tests of the PWA: offline search, realtime overlay, live mode (installs Chromium once)
	cd web/app && npx playwright install chromium && npx playwright test

# ---- Benchmarks ---------------------------------------------------------------------------------
bench: ## Python engine speed on ten queries (fixture; SPRINTER_BENCH_SNAPSHOT=dir for another, e.g. 5 days)
	cd server && uv run python -m sprinter_data.cases.resolve > /dev/null
	cd server && uv run python -m sprinter_data.verify.bench

bench-py: bench ## Same as `make bench` (the Python engine)

bench-ts: ## TypeScript engine speed on the fixture snapshot (build it first with `make cases`)
	cd web && SPRINTER_BENCH_SAMPLES=5 npx vitest run verify/src/engine.bench.test.ts --reporter=verbose
