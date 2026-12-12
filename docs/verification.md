# Verification

`make verify` is the correctness oracle. Engine work is done when it is green.

## What it runs

1. **Resolve** (Python, `sprinter_data.cases.resolve`).
   - Validates every `data/golden/*.yaml` and `data/negative/*.yaml`.
   - Builds (or reuses) the snapshot of each referenced fixture under `data/runtime/snapshots/`.
   - Looks up stations, trains and platforms.
   - Writes `data/runtime/verify/resolved-cases.json`.
2. **Run** (Python, `sprinter_data.verify`).
   - Loads the snapshots (checking SHA-256 first) and runs each case through `sprinter_engine`.
   - `make verify-ts` runs the same cases through the TypeScript engine (`web/verify`). The two
     reports must be identical while `web/engine` is the parity reference.

| Status | Golden case | Negative case |
|---|---|---|
| PASS | the transfer is in the results | not offered under any listed profile |
| FAIL | not found; the engine's diagnosis says why (infeasible with time breakdown, outside window, dominated, …) | offered under some profile (named) |
| PENDING | engine is still the stub | engine is still the stub (a stub offering nothing proves nothing) |
| ERROR | the case could not be validated or resolved; the message says what to change | same |

The exit code is 1 on any FAIL or ERROR, and on PENDING unless `--allow-pending` is given.
Since the real engine landed, `make check` and CI run it strictly (decision D14).

**Claude Code `Stop` hook** (`.claude/hooks/verify-on-stop.sh`, set in `.claude/settings.json`):
when a Claude turn ends with uncommitted changes under `web/engine`, `web/verify`,
`web/contracts`, `data/{golden,negative,fixtures,stations,baseline-recordings,models}`,
`config/modes.yaml` or the Python case/snapshot/contract code, it runs `make verify` (about 7 s).
On failure the summary goes back to Claude, which keeps working instead of stopping. It blocks
once per turn at most, so an unfixable failure is reported, not looped on. Turns that touch none
of those paths skip it. Review or disable it with `/hooks`.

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

For each recording, `sprinter_data/verify/baseline.py` searches the same pair over the departure window
NS answered for. It keeps our baseline (pass 1) itineraries that use trains only, and compares
the two sets by departure, arrival and number of transfers (train numbers are display only:
combined trains run under two numbers). A pair agrees when at most one itinerary differs.
Each difference is classified:

- **NS faster**: NS arrives earlier for the same departure. That would be a missed connection,
  an engine bug.
- **ours faster**: we accept a change NS refuses. This is expected until NS's IFF change times are loaded.

The comparison is reported, not enforced, until IFF is loaded (decision D13).

## Engine checks (Phase 3)

- The real engine replaced the stub; how it works is in `docs/engine.md`.
- `make verify` uses station artefacts from `data/stations/*.json` and the delay model from
  `data/models/delay-model.json` when they exist. Without them it uses heuristic geometry and
  reports risk as unknown, and says so in its last line.
- Coverage gate on `engine/src/transfer/**` (100%) and the engine overall (90%).
- Property tests (hypothesis in `server/tests/engine`, fast-check in `web/engine`; random
  networks): no emitted transfer needs more time than is available, and pass 2 is never worse
  than pass 1.
- `make engine-parity` compares the Python and the TypeScript engine on the fixture and on random
  networks (`docs/engine.md`, "Parity").
- Performance: `make bench` times typical queries on the Python engine (target: median ≤ 300 ms
  and slowest ≤ 1 s on a 5-day snapshot); `make bench-ts` times them on the TypeScript engine.

