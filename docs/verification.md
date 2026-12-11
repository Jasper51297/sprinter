# Verification

`make verify` is the correctness oracle. Engine work is done when it is green.

## What it runs

1. **Resolve** (Python, `sprinter_data.cases.resolve`).
   - Validates every `data/golden/*.yaml` and `data/negative/*.yaml`.
   - Builds (or reuses) the snapshot of each referenced fixture under `data/runtime/snapshots/`.
   - Looks up stations, trains and platforms.
   - Writes `data/runtime/verify/resolved-cases.json`.
2. **Run** (TypeScript, `web/verify`).
   - Loads the snapshots (checking SHA-256 first) and runs each case through the engine.

| Status | Golden case | Negative case |
|---|---|---|
| PASS | the transfer is in the results | not offered under any listed profile |
| FAIL | not found; the engine's diagnosis says why (infeasible with time breakdown, outside window, dominated, …) | offered under some profile (named) |
| PENDING | engine is still the stub | engine is still the stub (a stub offering nothing proves nothing) |
| ERROR | the case could not be validated or resolved; the message says what to change | same |

The exit code is 1 on any FAIL or ERROR, and on PENDING unless `--allow-pending` is given.
`make check` and CI pass `--allow-pending` until the engine lands (decision D12).

## Writing cases

- `make cases`: validate and resolve only. Fast; use it while writing.
- `make lookup FIXTURE=tt2027_20261214 DATE=2026-12-14 STATION=rtd TIME=8:03`: every train at
  a station, with numbers and platforms.
- `/sprint-case` (Claude Code skill): describe the connection in words and it writes the file.
- Format and pitfalls: `docs/golden-cases.md`.

## Baseline comparison (definition of done #3)

`data/baseline-recordings/` holds NS planner answers (trips v3) for 50 seeded-random train-only
station pairs on fixture `tt2027_20261214`, recorded on 2026-12-11 by `make verify-record` and
replayed offline. How they were drawn and normalised: `data/baseline-recordings/README.md`. The
NS API cannot plan past dates, so a new fixture needs a fresh recording before its dates pass.

## Planned

- Phase 3/4: the real engine replaces the stub.
- Coverage gate on `engine/src/transfer/**` (already configured).
- Property tests: no impossible transfer is ever emitted.
- Performance budget.
- `Stop` hook running `make verify`.
