# Sprinter

A Dutch train + metro journey planner for people who are willing to **run between platforms**.

Official planners drop any connection tighter than a per-station minimum change time sized
for an average traveller. Sprinter models *your* transfer time between *these two platforms*
(distance, stairs, escalators, your pace) and compares it with the real-time time available.
It shows the itineraries the official planners throw away, each one as a bet: slack in
seconds, the chance you make it, and what missing it costs you.

All routing runs on the Sprinter server. Its API plans every search with the Python engine
(`server/src/sprinter_engine`) on the current timetable snapshot, the station maps, the delay
model and the realtime overlay its worker keeps up to date (`POST /api/search`,
`POST /api/reestimate`), reports its data and status (`GET /api/status`), keeps your outcome log
(`/api/outcomes`) and asks NS for live train state (`POST /api/live`). The phone app (a PWA) is a
thin client of that API: it sends each question with your device token and profile and shows
the answer, so it needs a connection to your server. The same engine runs the verification
harness, the benchmarks and the parity check against the TypeScript engine (`web/engine`).

Decisions: `docs/decisions.md`. Writing test cases: `docs/golden-cases.md`. The app:
`docs/app.md`.

## Layout

| Path | Language | What |
|---|---|---|
| `server/` | Python 3.13 (uv) | API, realtime feed worker, data builders (GTFS, OSM, delay history, NS baseline recordings), routing engine (`sprinter_engine`), verification harness (`sprinter_data.verify`) |
| `web/app` | TypeScript | The PWA, a thin client of the API |
| `web/engine` | TypeScript | Routing engine kept as the parity reference for `sprinter_engine` (`make engine-parity`); the app does not use it |
| `web/verify` | TypeScript | Verification on `web/engine` (`make verify-ts`) and the TypeScript side of `make engine-parity` |
| `web/contracts` | TypeScript (generated) | Types, default profiles and API limits generated from the Python boundary contracts (`make codegen`) |
| `contracts/schema` | JSON Schema (generated) | Language-neutral contracts; also gives editor validation for YAML cases |
| `config/modes.yaml` | config | Which modes are enabled and their defaults (door-close lead, change times) |
| `data/fixtures` | data | Frozen, filtered timetables the test cases are pinned to |
| `data/stations` | data | Station artefacts built from OpenStreetMap (`make stations`) |
| `docs/` | docs | Decisions, data sources, models |

## Setup

Requires [uv](https://docs.astral.sh/uv/), Node ≥ 22 and Docker.

```bash
make setup      # install pinned Python + Node dependencies
make check      # lint, typecheck, generated-file check, tests, verify, engine parity (what CI runs)
```

### Secrets

Nothing secret is committed, and nothing secret ever reaches the app bundle. The server reads
its credentials from a local `.env`:

```bash
cp .env.example .env   # then fill in; .env is gitignored
```

The NS API key is used only by the server. Your phone authenticates to the server with a
device token; only the token's hash is stored in `.env`.

### Running it

```bash
make local-up     # containers on this machine only: http://localhost:8000 (make local-down to stop)
```

Open the address and enter your device token under **Settings**; the app uses it at once. The
api container serves the app and plans its searches; the worker container keeps the timetable,
delay model and realtime overlay up to date. Deploying behind Nginx Proxy Manager, and testing
locally: `docs/deploy.md`.

### Rebuilding the timetable fixtures

The fixtures in `data/fixtures/timetables/` are cut from the dated OVapi GTFS-NL feed
`NL-20261211`. To rebuild them, download that feed into `data/raw/gtfs-nl/NL-20261211/`
(see `data/fixtures/timetables/README.md`) and run `make fixtures`.

## Data and attribution

- Timetables: GTFS-NL by [OVapi](https://gtfs.ovapi.nl), from NDOV Loket data, CC0-1.0.
- Historical delays: [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data), CC BY 4.0.
- Station geometry: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, ODbL.
- Live train information: NS Reisinformatie API. Sprinter's transfer estimates are its own,
  not NS information.

Details and verification status: `docs/data-sources.md`.
