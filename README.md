# Sprinter

A Dutch train + metro journey planner for people who are willing to **run between platforms**.

Official planners drop any connection tighter than a per-station minimum change time sized
for an average traveller. Sprinter models *your* transfer time between *these two platforms*
(distance, stairs, escalators, your pace) and compares it with the real-time time available.
It shows the itineraries the official planners throw away, each one as a bet: slack in
seconds, the chance you make it, and what missing it costs you.

The phone app (a PWA) downloads the timetable snapshot, station maps and delay model from the
Sprinter server and searches on the phone, with the TypeScript engine (`web/engine`) in a Web
Worker. The server serves those files, the realtime overlay and live train state. The Python
engine (`server/src/sprinter_engine`) runs the verification harness, the benchmarks and the
parity check, and the API plans with it on `POST /api/search` and `POST /api/reestimate`; the
API also keeps an outcome log (`/api/outcomes`). The app does not call these routes.

Decisions: `docs/decisions.md`. Writing test cases: `docs/golden-cases.md`. The app:
`docs/app.md`.

## Layout

| Path | Language | What |
|---|---|---|
| `server/` | Python 3.13 (uv) | API, realtime feed worker, data builders (GTFS, OSM, delay history, NS baseline recordings), routing engine (`sprinter_engine`), verification harness (`sprinter_data.verify`) |
| `web/app` | TypeScript | The PWA; it runs `web/engine` in a Web Worker |
| `web/engine` | TypeScript | Routing engine run on the phone; the parity reference for `sprinter_engine` (`make engine-parity`) |
| `web/verify` | TypeScript | Verification on `web/engine` (`make verify-ts`) and the TypeScript side of `make engine-parity` |
| `web/contracts` | TypeScript (generated) | Types generated from the Python boundary contracts (`make codegen`) |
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

Deploying behind Nginx Proxy Manager, and testing locally: `docs/deploy.md`.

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
