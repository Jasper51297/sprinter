# Sprinter

A Dutch train, metro, tram and bus journey planner for people who are willing to **run between
platforms**.

Official planners drop any connection tighter than a per-station minimum change time sized
for an average traveller. Sprinter models *your* transfer time between *these two platforms*
(distance, stairs, escalators, your pace) and compares it with the real-time time available.
It shows the itineraries the official planners throw away, each one as a bet: slack in
seconds, the chance you make it, and what missing it costs you.

All routing runs on the Sprinter server. Each person has an account there: a username, passkeys
to sign in (Face ID, fingerprint or screen lock; no password) and recovery codes. Its API plans
every search with the routing engine (`server/src/sprinter_engine`, Python) on the current
timetable snapshot, the station maps, the delay model and the realtime overlay its worker keeps
up to date (`POST /api/search`, `POST /api/reestimate`), reports its data and status
(`GET /api/status`), keeps each account's profiles (`/api/profiles`), favourites
(`/api/favourites`) and outcome log (`/api/outcomes`), learns that account's pace and per-platform-pair corrections from it and plans
with them (`/api/calibration`, `docs/transfer-model.md`) and asks NS for live train state
(`POST /api/live`). The phone app (a PWA) is a thin client of that API: signed in with a
passkey, it sends each question with your profile's id and shows the answer, so it needs a
connection to your server. You can search leaving after a time or arriving by one, keep
favourite journeys with your account, and pick the station nearest to you (your location stays
on the phone). The app speaks Dutch and English (the phone's language unless Settings chooses
one), follows the phone's light or dark mode and text size, and works with screen readers. Admins manage sign-up and accounts in the app. The same engine runs
the verification harness (`make verify`) and the benchmark (`make bench`).

Decisions: `docs/decisions.md`. Writing test cases: `docs/golden-cases.md`. The app:
`docs/app.md`. Accounts and the threat model: `docs/security.md`.

## Layout

| Path | Language | What |
|---|---|---|
| `server/` | Python 3.13 (uv) | API, realtime feed worker, data builders (GTFS, OSM, delay history, NS baseline recordings), routing engine (`sprinter_engine`), verification harness (`sprinter_data.verify`) |
| `web/app` | TypeScript | The PWA, a thin client of the API |
| `web/contracts` | TypeScript (generated) | Types, default profiles and API limits generated from the Python boundary contracts (`make codegen`) |
| `contracts/schema` | JSON Schema (generated) | Language-neutral contracts; also gives editor validation for YAML cases |
| `config/modes.yaml` | config | Which modes are enabled and their defaults (door-close lead, change times) |
| `data/fixtures` | data | Frozen, filtered timetables the test cases are pinned to |
| `data/stations` | data | Station maps of every station with two or more platforms, built from OpenStreetMap (`make stations`); ODbL 1.0, © OpenStreetMap contributors |
| `data/official` | data | NS's standard change time per station from NS IFF (`make ns-change-times`), CC0 |
| `docs/` | docs | Decisions, data sources, models |

## Setup

Requires [uv](https://docs.astral.sh/uv/), Node ≥ 22 and Docker.

```bash
make setup      # install pinned Python + Node dependencies
make check      # lint, typecheck, generated-file check, tests, verify (what CI runs)
```

### Secrets

Nothing secret is committed, and nothing secret ever reaches the app bundle. The server reads
its credentials from a local `.env`:

```bash
cp .env.example .env   # then fill in; .env is gitignored
```

The NS API key is used only by the server. People sign in to the server with passkeys; the
session is an HttpOnly cookie the app cannot read. A device token, of which only the hash is in
`.env`, creates the first (admin) account and nothing else.

### Running it

```bash
make local-up     # containers on this machine only: http://localhost:8000 (make local-down to stop)
```

Open the address and create the admin account with your device token ("Create your admin
account": a username, a passkey, and 8 recovery codes to keep). After that, others can sign up
in the mode the admin chooses (open, invite-only or closed). The api container serves the app
and plans its searches; the worker container keeps the timetable, delay model and realtime
overlay up to date. Deploying behind Nginx Proxy Manager, and testing locally:
`docs/deploy.md`. Before inviting others, fill in the operator's name and contact for the privacy
notice in `web/app/src/operator.ts` (`docs/app.md`, "Accounts and signing in").

### Rebuilding the timetable fixtures

The fixtures in `data/fixtures/timetables/` are cut from the dated OVapi GTFS-NL feed
`NL-20261211`. To rebuild them, download that feed into `data/raw/gtfs-nl/NL-20261211/`
(see `data/fixtures/timetables/README.md`) and run `make fixtures`.

## Data and licences

- Timetables: GTFS-NL by [OVapi](https://gtfs.ovapi.nl), from NDOV Loket data, CC0-1.0.
- Change times: NS's standard change time per station, from NS IFF via
  [NDOV Loket](https://data.ndovloket.nl), CC0-1.0 (`data/official/`). Running Sprinter needs no
  NDOV account; only refreshing that file does (`data/official/README.md`).
- Historical delays: [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data), CC BY 4.0.
- Station maps (`data/stations/`): © [OpenStreetMap](https://www.openstreetmap.org/copyright)
  contributors, ODbL. They are kept apart from the CC0 change times.
- Live train information: NS Reisinformatie API. Sprinter's transfer estimates are its own,
  not NS information.

Details and verification status: `docs/data-sources.md`.
