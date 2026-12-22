# Sprinter — one entry point for everything. Run `make help`.
# Python lives in server/ (uv), TypeScript in web/ (npm workspaces).

SHELL := /bin/bash
.DEFAULT_GOAL := help

FEED_DIR  := data/raw/gtfs-nl
FIXTURES  := data/fixtures/timetables
FIXTURE_WORKDIR := data/raw
SNAPSHOTS := data/runtime/snapshots
RESOLVED  := data/runtime/verify/resolved-cases.json

.PHONY: help setup lint format typecheck test verify cases lookup check fixtures codegen codegen-check
.PHONY: osm-download station-targets stations station osm-survey

# ---- Setup, checks, verification, codegen, fixtures ---------------------------------------------
.PHONY: help setup lint format typecheck test verify cases lookup check fixtures codegen codegen-check bench test-py golden-outcomes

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

# The Python tests run in parallel processes (pytest-xdist): PYTEST_WORKERS=auto starts one per
# CPU core; a number starts that many; 0 runs every test in one process (for a debugger).
PYTEST_WORKERS ?= auto

test-py: export SPRINTER_PYTEST_WORKERS = $(PYTEST_WORKERS)
test-py: ## Python tests in parallel (PYTEST_WORKERS=auto|N|0); coverage ≥85 % overall, ≥90 % sprinter_engine, 100 % sprinter_engine/transfer
	cd server && uv run coverage erase
	cd server && uv run pytest -n "$$SPRINTER_PYTEST_WORKERS" --dist worksteal --cov --cov-report= --cov-fail-under=0
	cd server && NUMBA_DISABLE_JIT=1 uv run pytest -n "$$SPRINTER_PYTEST_WORKERS" --dist worksteal $(ENGINE_EXAMPLE_TESTS) --cov --cov-append --cov-report= --cov-fail-under=0
	cd server && uv run coverage report
	@cd server && printf 'sprinter_engine: ' && uv run coverage report --include='src/sprinter_engine/*' --fail-under=90 --format=total
	@cd server && printf 'sprinter_engine/transfer: ' && uv run coverage report --include='src/sprinter_engine/transfer/*' --fail-under=100 --format=total

verify: ## Golden / negative / baseline verification (the correctness oracle) on the routing engine
	cd server && uv run python -m sprinter_data.cases.resolve
	cd server && uv run python -m sprinter_data.verify --cases ../$(RESOLVED) --snapshots ../$(SNAPSHOTS) \
	  --recordings ../data/baseline-recordings

cases: ## Check your golden/negative cases against their timetables (fast, while writing them)
	cd server && uv run python -m sprinter_data.cases.resolve --strict

golden-outcomes: ## Golden cases' observed outcomes as an import file (data/runtime/golden-outcomes.json); USERNAME=name also imports it into that account
	cd server && uv run python -m sprinter_data.cases.resolve
	cd server && uv run python -m sprinter_data.calibration.golden --cases ../$(RESOLVED) --snapshots ../$(SNAPSHOTS) \
	  --out ../data/runtime/golden-outcomes.json
	$(if $(USERNAME),cd server && uv run python -m sprinter_api.accounts.import_outcomes --username '$(USERNAME)' \
	  --file ../data/runtime/golden-outcomes.json)

lookup: ## Trains at a station: make lookup FIXTURE=tt2027_20261214 DATE=2026-12-14 STATION=rtd TIME=8:03
	@test -n "$(FIXTURE)" -a -n "$(DATE)" -a -n "$(STATION)" || { echo 'need FIXTURE, DATE and STATION'; exit 2; }
	cd server && uv run python -m sprinter_data.cases.lookup --fixture '$(FIXTURE)' --date '$(DATE)' \
	  --station '$(STATION)' $(if $(TIME),--time '$(TIME)') $(if $(TRAIN),--train '$(TRAIN)')

codegen: ## Regenerate JSON Schema, TS types, default profiles and the contract and search samples
	cd server && uv run python -m sprinter_contracts.export && uv run python -m sprinter_data.snapshot.sample
	cd server && uv run python -m sprinter_api.codegen
	cd web && node contracts/scripts/codegen.ts

codegen-check: ## Fail if generated contract files are out of date
	cd server && uv run python -m sprinter_contracts.export --check
	cd server && uv run python -m sprinter_api.codegen --check
	cd web && node contracts/scripts/codegen.ts --check

check: lint typecheck codegen-check test ## The code checks CI runs (CI adds e2e, audit, lint-ci, secrets-scan, sast-web, image checks)
	$(MAKE) verify

# FEED_DIR (the directory that holds NL-20261211/), FIXTURES (where the fixtures are written) and
# FIXTURE_WORKDIR (scratch space for extraction) may be relative to the repository or absolute.
# They reach scripts/fixtures.sh through the environment, never through the shell's parser.
fixtures: export FIXTURE_FEED_DIR = $(FEED_DIR)
fixtures: export FIXTURE_OUT_DIR = $(FIXTURES)
fixtures: export FIXTURE_WORK_DIR = $(FIXTURE_WORKDIR)
fixtures: ## Rebuild the frozen timetable fixtures from a downloaded GTFS-NL zip (FEED_DIR=dir; see data/fixtures/timetables/README.md)
	scripts/fixtures.sh

# ---- Upstream data: NS API, delay model, realtime bindings, local servers ---------------------
# Targets that talk to upstream APIs read secrets from the server's .env. Point a worktree at the
# real file with SPRINTER_ENV_FILE=/path/to/.env (default: .env in the repo root).

.PHONY: ns-check coach-check verify-record delay-model line-delays ns-change-times

ns-check: ## Call NS departures/journey/trips once each; print statuses, rate-limit headers, field names
	cd server && uv run python -m sprinter_data.ns.check

coach-check: export COACH_STATIONS = $(STATIONS)
coach-check: export COACH_TRAINS = $(TRAINS)
coach-check: export COACH_SNAPSHOT = $(SNAPSHOT)
coach-check: ## Compare NS-published train positions with the stop-board rule (NS key; a snapshot with today's trains: SNAPSHOT=dir; STATIONS=ut,ehv TRAINS=4 DETAIL=1)
	cd server && uv run python -m sprinter_data.ns.coach_check $(if $(DETAIL),--detail)

verify-record: ## Record NS trips v3 answers for 50 seeded station pairs into data/baseline-recordings (needs the NS key)
	cd server && uv run python -m sprinter_data.ns.baseline

delay-model: ## Download the 3 latest complete Rijden de Treinen months (CC BY 4.0) and fit data/models/delay-model.json
	cd server && uv run python -m sprinter_data.delays.fit --download --months 3

# ARCHIVE, FEED and OUT may be relative to the repository or absolute; they reach the fit through
# the environment, never through the shell's parser.
line-delays: export LINE_DELAYS_ARCHIVE = $(abspath $(ARCHIVE))
line-delays: export LINE_DELAYS_FEED = $(abspath $(FEED))
line-delays: export LINE_DELAYS_OUT = $(abspath $(or $(OUT),data/models/line-delay-model.arrow))
line-delays: ## Fit the metro, tram and bus delay model from a realtime archive and print its coverage: make line-delays ARCHIVE=dir FEED=gtfs.zip [OUT=file]
	@test -n "$$LINE_DELAYS_ARCHIVE" -a -n "$$LINE_DELAYS_FEED" || { echo 'need ARCHIVE and FEED'; exit 2; }
	cd server && uv run python -m sprinter_data.delays.line_fit --archive "$$LINE_DELAYS_ARCHIVE" \
	  --feed "$$LINE_DELAYS_FEED" --out "$$LINE_DELAYS_OUT"

ns-change-times: ## Maintainers with a signed GOVI agreement (SPRINTER_NDOV_AGREEMENT=signed): refresh data/official/ns-change-times.csv from NS IFF
	cd server && uv run python -m sprinter_data.ns.iff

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
	@echo "Open http://localhost:$${SPRINTER_LOCAL_PORT:-8000}; the first account is claimed with the device token."

local-down: ## Stop the local test containers (keeps their data; make local-down V=1 deletes it)
	$(LOCAL_COMPOSE) down $(if $(V),--volumes)

local-logs: ## Follow the local test containers' logs
	$(LOCAL_COMPOSE) logs -f

# ---- Station artefacts from OpenStreetMap -----------------------------------------------------
.PHONY: osm-download station-targets stations station osm-survey

osm-download: ## Download the Geofabrik Netherlands OSM extract once (~1.4 GB, data/raw/osm)
	cd server && uv run python -m sprinter_data.osm.download

# OSM_PBF=file and OSM_CLIPS=dir read the extract and keep the clips elsewhere (absolute paths).
# They, and STATION, reach the command through the environment, never through the shell's parser.
OSM_ARGS = $${OSM_PBF_FILE:+--pbf="$$OSM_PBF_FILE"} $${OSM_CLIPS_DIR:+--clips="$$OSM_CLIPS_DIR"}

# The targets of the station maps: every complex with 2+ platforms, one of them train, metro or
# tram, in the full GTFS-NL feed of the fixtures (FEED_DIR holds NL-20261211/) on their dates.
station-targets: export TARGETS_FEED = $(FEED_DIR)/NL-20261211/NL-20261211.gtfs.zip
station-targets: export TARGETS_WORKDIR = $(abspath $(FIXTURE_WORKDIR))
station-targets: ## Station-map targets (data/fixtures/station-targets) from a downloaded GTFS-NL zip (FEED_DIR=dir)
	@test -f "$$TARGETS_FEED" || { echo 'download the source feed first (see data/fixtures/timetables/README.md)'; exit 1; }
	cd server && uv run python -m sprinter_data.osm.targets --gtfs="$$(cd .. && realpath "$$TARGETS_FEED")" \
		--dates=20261214,20261215 --workdir="$$TARGETS_WORKDIR"

stations: export OSM_PBF_FILE = $(OSM_PBF)
stations: export OSM_CLIPS_DIR = $(OSM_CLIPS)
stations: ## Station maps (data/stations) from OSM for every station-map target, and their CSV tables
	cd server && uv run python -m sprinter_data.osm.build $(OSM_ARGS)

station: export OSM_PBF_FILE = $(OSM_PBF)
station: export OSM_CLIPS_DIR = $(OSM_CLIPS)
station: export STATION_CODES = $(STATION)
station: ## One station's map from OSM: make station STATION=rtd (NS code or complex id; tables too)
	@test -n "$$STATION_CODES" || { echo 'need STATION (NS code such as rtd, or a complex id)'; exit 2; }
	cd server && uv run python -m sprinter_data.osm.build --stations="$$STATION_CODES" $(OSM_ARGS)

osm-survey: ## OSM coverage survey of every target complex, or STATION=rtd,ut (Markdown on stdout)
	cd server && uv run python -m sprinter_data.osm.survey $(if $(STATION),--stations '$(STATION)')

# ---- PWA ----------------------------------------------------------------------------------------
.PHONY: app e2e

app: ## Build the PWA into web/app/dist
	cd web && npm run build

# CI sets PLAYWRIGHT_INSTALL_FLAGS=--with-deps (Chromium's system libraries, installed with apt).
PLAYWRIGHT_INSTALL_FLAGS ?=

e2e: ## Browser tests of the PWA against a stand-in server: search, realtime, no token, no connection, offline shell, outcomes, live mode (installs Chromium once)
	cd web/app && npx playwright install $(PLAYWRIGHT_INSTALL_FLAGS) chromium && npx playwright test

# ---- Benchmarks ---------------------------------------------------------------------------------
bench: ## Routing engine speed on ten queries, then with trams and with buses (fixtures; SPRINTER_BENCH_SNAPSHOT=dir for another, e.g. 5 days)
	cd server && uv run python -m sprinter_data.cases.resolve > /dev/null
	cd server && uv run python -m sprinter_data.verify.bench

# ---- Supply chain and CI (docs/security.md, "Supply chain and CI") -----------------------------
# The scripts run each tool in a container; the images are pinned in scripts/tools.Dockerfile.
.PHONY: audit audit-py audit-web lint-ci secrets-scan sast-web image scan-image smoke-image

# pip-audit runs through uvx at this version (it is not in uv.lock); Dependabot does not see it.
PIP_AUDIT_VERSION := 2.10.1
IMAGE ?= sprinter:local

audit: audit-py audit-web ## Dependency audits: pip-audit (uv.lock) and npm audit (package-lock.json)

audit-py: ## pip-audit of every locked Python dependency, hash-checked, without pip
	set -o pipefail; cd server && uv export --frozen --no-emit-project --quiet \
	  | uvx --python 3.13 pip-audit==$(PIP_AUDIT_VERSION) --strict --progress-spinner off \
	      --disable-pip --require-hashes -r /dev/stdin

audit-web: ## npm audit of the web workspace (fails on high or critical)
	cd web && npm audit --audit-level=high

lint-ci: ## Lint workflows (actionlint, zizmor), Dockerfiles (hadolint), shell scripts (shellcheck)
	scripts/lint-ci.sh

secrets-scan: ## gitleaks over the full git history (never the working tree, which holds .env)
	scripts/secrets-scan.sh

sast-web: ## Semgrep security rules over the TypeScript in web/, offline
	scripts/sast-web.sh

image: ## Build the image for this machine as $(IMAGE), with today's Debian security updates
	docker buildx build --load --build-arg SECURITY_UPDATES_STAMP=local-$$(date +%F) -t $(IMAGE) .

scan-image: ## Trivy scan of $(IMAGE): fails on HIGH or CRITICAL with a fix (see .trivyignore)
	scripts/scan-image.sh $(IMAGE)

smoke-image: ## Run $(IMAGE) hardened like compose.yaml; check health, token, origin, uid, read-only
	scripts/smoke-image.sh $(IMAGE)
