# Verification

`make verify` is the correctness oracle. Engine work is done when it is green.

## What it runs

1. **Resolve** (Python, `sprinter_data.cases.resolve`).
   - Validates every `data/golden/*.yaml` and `data/negative/*.yaml`.
   - Builds (or reuses) the snapshot of each fixture that a case or a baseline recording refers
     to, under `data/runtime/snapshots/`.
   - Looks up stations, trains and platforms.
   - Writes `data/runtime/verify/resolved-cases.json`.
2. **Run** (Python, `sprinter_data.verify`).
   - Loads the snapshots (checking SHA-256 first) and runs each case through the routing engine
     (`sprinter_engine`).
   - Golden case: `explain_transfer` for the expected transfer, on the case's query with a
     one-hour window and up to four transfers.
   - Negative case: for each of the case's profiles, a search from the inbound train's previous
     stop to the onward train's next stop, leaving when the inbound train leaves that stop, with
     no window and at most one transfer.

| Status | Golden case | Negative case |
|---|---|---|
| PASS | the transfer is in the results | not offered under any of the case's profiles |
| FAIL | not found; the engine's diagnosis says why (infeasible with time breakdown, outside window, dominated, saves no time, …) | offered under some profile (named) |
| ERROR | the case could not be validated or resolved; the message says what to change | same |

The exit code of `make verify` is 1 on any FAIL or ERROR. `make check` and CI run it
(decision D14).

The report also counts a fourth status, PENDING, which would fail the run too; the harness never
produces it.

**Claude Code `Stop` hook** (`.claude/hooks/verify-on-stop.sh`, set in `.claude/settings.json`):
when a Claude turn ends with uncommitted or untracked changes under `server/src/sprinter_engine`,
`server/src/sprinter_data/{verify,cases,snapshot}`, `server/src/sprinter_contracts`,
`data/{golden,negative,fixtures,stations,baseline-recordings,models,official}` or
`config/modes.yaml`, it runs `make verify`. On failure the summary goes back to Claude, which
keeps working instead of stopping. It blocks once per turn at most, so an unfixable failure is
reported, not looped on. Turns that touch none of those paths skip it. Review or disable it
with `/hooks`.

## Writing cases

- `make cases`: validate and resolve only, and exit 1 if any case has an error. Fast; use it
  while writing.
- `make lookup FIXTURE=tt2027_20261214 DATE=2026-12-14 STATION=rtd TIME=8:03`: every train at
  a station, with numbers and platforms.
- `/sprint-case` (Claude Code skill): describe the connection in words and it writes the file.
- Format and pitfalls: `docs/golden-cases.md`.

## Baseline comparison (decision D13)

`data/baseline-recordings/` holds NS planner answers (trips v3) for 50 seeded-random train-only
station pairs on fixture `tt2027_20261214`, recorded on 2026-12-11 by `make verify-record` and
replayed offline. How they were drawn and normalised: `data/baseline-recordings/README.md`. The
NS API cannot plan past dates, so a new fixture needs a fresh recording before its dates pass.

For each recording, `sprinter_data/verify/baseline.py` searches the same pair over the departure
window NS answered for, with the Running profile. It keeps our baseline (pass 1) itineraries that
use trains only and leave inside that window, and compares the two sets by departure, arrival
and number of transfers (train numbers are display only: combined trains run under two numbers).
A pair agrees when at most one itinerary is unmatched (`tolerance`, 1 in `make verify`); the
report states the tolerance it used. Every recording is also classified, whether it agrees
within the tolerance or not:

- **NS faster**: NS arrives earlier for the same departure: pass 1 misses a connection NS makes.
  Either the engine is wrong, or NS allows a change in less time than the conservative model
  uses. Pass 1 uses NS's published standard change time per station
  (`data/official/ns-change-times.csv`, decision D28) wherever no GTFS change rule applies; NS's
  planner sometimes plans a change below that time without such a rule (in the recordings:
  Amsterdam Centraal, platform 1 → 2b in 3 minutes, where the station's time is 5 minutes;
  Zevenaar, platform 3 → 1 in 2 minutes, where it is 4 minutes).
- **ours faster**: we arrive earlier for the same departure: we accept a change NS refuses, or NS
  leaves that itinerary out because another of its own (leaving later, arriving as early)
  replaces it.

A difference that is neither lists itineraries only one side has, for example alternatives NS
shows with more changes or a later arrival than the best itinerary for the same departure.

The report's first line counts the recordings that agree within the tolerance and those that
differ; the second counts both classes over all recordings. Then a `DIFF` line follows for each
recording outside the tolerance and a `CLASS` line for each recording within it that has a class
(at most 8 of each), with the itineraries only one side has.

The comparison is reported; it does not change the exit code (decision D13).

## Engine checks

How the engine works is in `docs/engine.md`.

- `make verify` uses station artefacts from `data/stations/*.json` and the delay model from
  `data/models/delay-model.json` when they exist. Without them it uses heuristic geometry and
  reports risk as unknown, and says so in its last line.
- Coverage gates: `make test-py` (part of `make test`; the tests run in parallel processes,
  see `docs/engine.md`, "Tests, coverage and speed") requires 100 % of
  `sprinter_engine/transfer`, 90 % of `sprinter_engine` and 85 % of `server/src`.
- Property tests (hypothesis in `server/tests/engine`; random networks): no emitted transfer
  needs more time than is available, and pass 2 is never worse than pass 1.
- Performance: `make bench` times ten typical queries, on the fixture and on the tram fixture,
  and five tram queries, and prints the times; no time fails it.

## Train positions (`make coach-check`, decision D30)

`make coach-check` compares where NS says trains stand with where the stop-board rule puts
them, for a few stations where NS publishes positions (`server/src/sprinter_data/ns/coach_check.py`).
It needs the NS key (`SPRINTER_ENV_FILE`) and a timetable snapshot holding today's trains, since
NS gives a train's length only for today. It prints numbers only and writes nothing.

- **The snapshot.** Without `SNAPSHOT`, it takes the snapshot the worker put in service
  (`runtime/snapshots/current.json` under `SPRINTER_DATA_DIR`), else the first snapshot under
  `runtime/snapshots` whose manifest lists today. A fixture snapshot holds only its own dates.
  On the server, copy the directory that `/data/runtime/snapshots/current.json` names out of
  the `sprinter-data` volume and pass it: `make coach-check SNAPSHOT=/path/to/copy`.
- **Options.** `STATIONS=ut,ehv,shl` (NS codes), `TRAINS=4` (departures per station, 1–20, one
  NS call each plus one per station), `DETAIL=1` (each comparison: the difference in metres,
  the coaches, the direction along the platform's axis and how many NS items agreed). They reach
  the tool through the environment, not the shell.
- **What it reports.** Per station: trains asked, compositions, answers with NS platform items,
  NS positions, refused alignments (too few items agreeing, or ambiguous), stop-board positions
  and comparisons; then the median difference of the front and the share within 10 m.

`STOP_BOARD_RISK_KNOWN` (false) and `TRUSTED_ALIGN_ITEMS` (4) in
`server/src/sprinter_engine/transfer/constants.py` decide which positions give a change a known
risk (`docs/transfer-model.md`, "Validated positions and risk").

