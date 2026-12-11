# CLAUDE.md — Sprinter

A Dutch train + metro journey planner for people willing to run between platforms. It shows
the tight connections official planners discard, each presented as a *bet* (slack, chance of
making it, cost of missing it). Read `docs/decisions.md` before changing anything structural.

## Layout

- `server/`: **Python 3.13** (uv). API (FastAPI), feed worker, offline data builders. Default language.
- `web/`: **TypeScript** (npm workspaces). Only `engine/` (pure routing), `verify/` (harness), `contracts/` (generated types), and later `app/` (PWA). TS is used only because offline search must run on the phone.
- `data/fixtures/`: frozen timetable fixtures. Golden cases are pinned to them, so **never regenerate them silently**.
- `docs/`: decisions, data sources, models, verification.

## Commands

`make help` · `make setup` · `make lint` · `make typecheck` · `make test` · `make verify` · `make cases` · `make lookup` · `make codegen` · `make check` (everything CI runs)

**Verification:** `make verify` resolves `data/golden` + `data/negative` (Python) and runs them through the engine (TS). Statuses: PASS / FAIL / PENDING (engine is the stub) / ERROR (case can't be resolved). `make verify` also replays 50 recorded NS planner answers against our pass 1 (report only until NS's IFF change times are loaded, decision D13). Use the `/sprint-case` skill to add cases.

**Contracts:** Python pydantic models in `server/src/sprinter_contracts/` are the single source of truth for every Python↔TS boundary (snapshot, station artefacts, delay model, realtime, cases). Change them there, run `make codegen`, commit the generated files. Never hand-edit `contracts/schema/` or `web/contracts/src/generated/`. Engine-internal types live in `web/engine/src/contracts.ts`.

## Rules (each one was learned or decided; keep them)

1. **Time.** The engine uses UTC epoch seconds (`Epoch`). Europe/Amsterdam is for display only. Never use naive datetimes (ruff `DTZ` enforces this in Python).
2. **GTFS times are not clock times.** They are offsets from local noon − 12 h of the service date, and they can exceed `24:00:00`. DST days (last Sunday of March/October) need their own tests.
3. **Platform codes are strings** (`"5a"`, `"1-2"`). In GTFS-NL, `5`, `5a` and `5b` are *separate* stops under one `stoparea:*` parent. Metro platforms have no `platform_code`.
   - **Train and metro are often separate stop areas** (Rotterdam/Den Haag/Amsterdam Centraal, 16 in total). The snapshot builder merges a metro-only area into the nearest rail station within 250 m, so a complex = one interchange. Some RET stop areas are literally named "Onbekend".
   - **polars joins don't preserve row order and never match null keys.** Sort after joining; filter with predicates instead of anti-joining on nullable columns.
4. **No secret ever reaches the client, the repo, or a `VITE_*` variable.**
   - The NS key lives only in the server's `.env` (gitignored; `.env.example` is the template).
   - The phone authenticates with a device token whose *hash* is in `.env`.
5. **Never widen the transfer model to make a failing golden case pass.** Fix the model or fix the case, and say which and why.
6. **The engine is pure:** no I/O, no `Date`, no `Math.random` (eslint enforces this; the engine tsconfig has no Node/DOM types). Time and randomness are arguments.
7. **Boarding after the whistle is a profile choice, off by default (decision M11).** The NS door-close lead (20 s before the published departure) applies to the personal model only when the profile's `respectDoorCloseLead` is on. Pass 1 and fallbacks always keep it. A transfer that needs boarding after the whistle always shows the *boards after the whistle* risk driver.
8. **Honesty.**
   - Aggressive options always carry their fallback and risk.
   - When risk can't be estimated, it is `unknown` (`pMake = null`), never a silent guess.
   - Aggressive options are labelled as a Sprinter estimate, not NS information.
9. **Privacy.**
   - Journey history, outcome logs and calibration stay on the phone (IndexedDB).
   - The server never logs journey contents. Anything that identifies a journey goes in a POST body, not a URL.
10. **Data etiquette.**
    - OVapi: ≤1 request per feed per minute, conditional GET, User-Agent contact string from `.env`, back off on 429.
    - NS API: only via the server, cached.
    - Never scrape consumer apps or websites.
11. **Licences.**
    - GTFS-NL is CC0, but its `shapes.txt` is ODbL and ticketing files are NC-ND, so they are excluded from fixtures and snapshots.
    - Rijden de Treinen is CC BY 4.0 (attribution). OSM is ODbL (attribution).
    - NS forbids its logo in our app.
12. **Hand-written YAML** (cases, overrides) is loaded with `sprinter_contracts.yamlio` (no YAML 1.1 sexagesimal numbers or yes/no booleans). Never use `yaml.safe_load` for those files.
13.  Explain TS changes in plain prose. Keep their touchpoints language-neutral (YAML cases, `make` targets).
14. **Organisation policy:** when writing code, apply the `pmc-secure-coding` skill. Pin dependencies (`uv.lock`, `package-lock.json`, exact versions) and pin Actions to commit SHAs.
