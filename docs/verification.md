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
   - Loads the snapshots (checking SHA-256 first) and runs each case through the Python engine
     (`sprinter_engine`).
   - Golden case: `explain_transfer` for the expected transfer, on the case's query with a
     one-hour window and up to four transfers.
   - Negative case: for each of the case's profiles, a search from the inbound train's previous
     stop to the onward train's next stop, leaving when the inbound train leaves that stop, with
     no window and at most one transfer.
   - `make verify-ts` runs the same cases through the TypeScript engine (`web/verify`) and prints
     a report in the same format. No target compares the two reports.

| Status | Golden case | Negative case |
|---|---|---|
| PASS | the transfer is in the results | not offered under any of the case's profiles |
| FAIL | not found; the engine's diagnosis says why (infeasible with time breakdown, outside window, dominated, saves no time, …) | offered under some profile (named) |
| ERROR | the case could not be validated or resolved; the message says what to change | same |

The exit code of `make verify` is 1 on any FAIL or ERROR. `make check` and CI run it
(decision D14).

The report also counts a fourth status, PENDING, which the Python harness never produces. The
TypeScript harness (`make verify-ts`) gives PENDING only with an engine that reports itself as
not implemented (the stub in `web/engine/src/stub.ts`, used in tests), and fails on it unless
`--allow-pending` is passed (`make verify-ts VERIFY_FLAGS=--allow-pending`).

**Claude Code `Stop` hook** (`.claude/hooks/verify-on-stop.sh`, set in `.claude/settings.json`):
when a Claude turn ends with uncommitted or untracked changes under `web/engine`, `web/verify`,
`web/contracts`, `server/src/sprinter_engine`, `server/src/sprinter_data/{verify,cases,snapshot}`,
`server/src/sprinter_contracts`, `data/{golden,negative,fixtures,stations,baseline-recordings,models}`
or `config/modes.yaml`, it runs `make verify`. On failure the summary goes back to Claude, which
keeps working instead of stopping. It blocks once per turn at most, so an unfixable failure is
reported, not looped on. Turns that touch none of those paths skip it. Review or disable it with
`/hooks`.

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
report states the tolerance it used. Each difference is classified:

- **NS faster**: NS arrives earlier for the same departure. That would be a missed connection,
  an engine bug.
- **ours faster**: we accept a change NS refuses. The snapshots have no NS station change times
  (`standard_change_s = -1`), so the conservative model uses the 180 s rail default where NS may
  require more.

The comparison is reported; it does not change the exit code (decision D13).

## Engine checks

How the engine works is in `docs/engine.md`.

- `make verify` uses station artefacts from `data/stations/*.json` and the delay model from
  `data/models/delay-model.json` when they exist. Without them it uses heuristic geometry and
  reports risk as unknown, and says so in its last line.
- Coverage gates: `make test-py` requires 100 % of `sprinter_engine/transfer`, 90 % of
  `sprinter_engine` and 85 % of `server/src`; `npm run test:coverage` (part of `make test`)
  requires 100 % of `web/engine/src/transfer/**` and 90 % of `web/engine/src/**`.
- Property tests (hypothesis in `server/tests/engine`, fast-check in `web/engine/src`; random
  networks): no emitted transfer needs more time than is available, and pass 2 is never worse
  than pass 1.
- `make engine-parity` compares the Python and the TypeScript engine on the fixture and on random
  networks (`docs/engine.md`, "Parity").
- Performance: `make bench` times ten typical queries on the Python engine and `make bench-ts` on
  the TypeScript engine. Both print the times; `make bench-ts` fails only when the slowest query
  takes 3 s or more.
