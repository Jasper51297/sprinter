# CLAUDE.md — Sprinter

A Dutch train, metro, tram and bus journey planner for people willing to run between platforms. It shows
the tight connections official planners discard, each presented as a *bet* (slack, chance of
making it, cost of missing it). Read `docs/decisions.md` before changing anything structural.

## Layout

- `server/`: **Python 3.13** (uv), the default language for new code. API (FastAPI), the routing engine (`sprinter_engine`, pure), feed worker, data builders, the verification harness and the benchmark. All routing is Python and runs here: the API plans every search, with the signed-in account's profile and calibration.
  - `sprinter_api/accounts/`: accounts (decisions D17–D20): the account tables in `sprinter.db`, passkeys (WebAuthn, `webauthn` package), session cookies, recovery codes and links, the claim of the first admin account, the self-service, profile and admin routes, the inactive-account cleanup, and the outcome import into an account (`make golden-outcomes USERNAME=…`).
  - `sprinter_api/guard.py` checks origin, session cookie and body size before any route runs; `limits.py` holds the per-account, per-address and global limits.
- `web/`: **TypeScript** (npm workspaces), only the phone app and what it imports: `app/` (the PWA, a thin client of the API with no offline search) and `contracts/` (types, default profiles and limits generated from the Python contracts). New TypeScript goes only into the phone app.
- `data/fixtures/`: frozen timetable fixtures. Golden cases are pinned to them, so **never regenerate them silently**.
- `data/official/`: NS's standard change time per station from NS IFF (CC0, decision D28), read by the snapshot builder; refreshed only by `make ns-change-times`.
- `docs/`: decisions (the ADR log), engine, models, app, data sources, verification, security, deployment.

## Documentation style

Documentation describes the code as it currently is, not how it came to be.

Write for a reader who has never seen this project, is not in this
conversation, and does not care what changed. Assume they are reading the
document a year from now to understand how the system works.

- Present tense, descriptive. "The loader reads X and returns Y."
- No history, no decisions, no comparisons: never "now", "previously",
  "we switched to", "instead of", "this was added because", "note that
  we chose".
- Describe behaviour and structure: what each module is responsible for,
  what goes in and comes out, how the parts connect, how to run it,
  what the configuration means.
- Document only what you verified by reading the code. If something is
  unclear from the code, say so explicitly rather than inferring it from
  our discussion.
- Rationale belongs in commit messages and ADRs, not in README or module
  docs. The one exception: a constraint that limits how the code may be
  changed — state it as a current property ("Input files must be read
  in a single pass; the parser does not support seeking"), not as a story.

Test every sentence: if it only makes sense to someone who watched the
code being written, delete it.

## Commands

`make help` · `make setup` · `make lint` · `make typecheck` · `make test` · `make verify` · `make cases` · `make lookup` · `make golden-outcomes` · `make codegen` · `make bench` · `make e2e` · `make local-up` / `make local-down` · `make check` (everything CI runs)

**Verification:** `make verify` resolves `data/golden` + `data/negative` and runs them through the routing engine. Statuses: PASS / FAIL / ERROR (case can't be resolved); any FAIL or ERROR fails the run. It also replays 50 recorded NS planner answers against pass 1; that comparison is reported, never enforced (decision D13). Use the `/sprint-case` skill to add cases. A Claude Code `Stop` hook runs `make verify` when a turn changed routing inputs.

**Contracts:** Python pydantic models in `server/src/sprinter_contracts/` are the single source of truth for the data files (snapshot, station artefacts, delay model, realtime overlay, cases, baseline recordings) and for everything the API exchanges with the app: search and re-estimate (`search.py`: requests, `SearchView`, profile ranges), status, station options, the outcome log (`outcome.py`), accounts, passkeys, sessions, profiles and admin (`account.py`), live state and error bodies (`ApiError`). `make codegen` also writes the engine's default profiles (`web/contracts/src/generated/profiles.ts`) and a recorded search (`data/fixtures/snapshots/sample-search.json`). Change them there, run `make codegen`, commit the generated files. Never hand-edit `contracts/schema/` or `web/contracts/src/generated/`. The engine's own types live in `server/src/sprinter_engine/types.py`; the API's JSON is what `sprinter_engine/serialize.py` writes from them.

## Rules (keep all of them)

1. **Time.** The engine uses UTC epoch seconds (`Epoch`). Europe/Amsterdam is for display only. Never use naive datetimes (ruff `DTZ` enforces this in Python).
2. **GTFS times are not clock times.** They are offsets from local noon − 12 h of the service date, and they can exceed `24:00:00`. DST days (last Sunday of March/October) need their own tests.
3. **Platform codes are strings** (`"5a"`, `"1-2"`, tram `"A"`, bus `"B"`). In GTFS-NL, `5`, `5a` and `5b` are *separate* stops under one `stoparea:*` parent. Metro platforms have no `platform_code`, most tram stops have none either (80 of 1,275 do), and nor do most bus stops (1,650 of 41,996 do: A–M at bus stations). Bus stop names read "Town, Stop" ("Utrecht, Neude"); train, metro and tram names carry no town. Codes of different modes never mean one physical platform.
   - **Train, metro, tram and bus are often separate stop areas** (Rotterdam/Den Haag/Amsterdam Centraal, 16 in total for metro). The snapshot builder merges a metro-only area into the nearest rail station within 250 m, and tram and bus areas by decisions D31 and D32's rules, so a complex = one interchange. Some RET stop areas are literally named "Onbekend".
   - **A stop served by tram and bus is a tram platform** in the snapshot. Gates, door leads and change times follow the trips' modes (a bus there is a bus); what describes the stop itself (one physical platform, the street heuristic) follows the platform's.
   - **polars joins don't preserve row order and never match null keys.** Sort after joining; filter with predicates instead of anti-joining on nullable columns.
4. **No secret ever reaches the client, the repo, or a `VITE_*` variable.**
   - The NS key lives only in the server's `.env` (gitignored; `.env.example` is the template).
   - The device token (its *hash* in `.env`) is used only to claim the first admin account (decision D17); once an admin exists the server refuses it everywhere.
   - No session secret reaches JavaScript: the session token travels only in the HttpOnly `__Host-sprinter` cookie, and the server stores its SHA-256.
5. **Never widen the transfer model to make a failing golden case pass.** Fix the model or fix the case, and say which and why.
6. **The engine is pure:** `sprinter_engine` does no I/O and never reads the clock or randomness itself (no `time.time`, `datetime.now`, `random`). Time and randomness are arguments; the caller loads the data and passes it in. Enforced by ruff's banned-api list and an AST test (`server/tests/engine/test_basics.py`).
7. **Boarding after the whistle is a profile choice, off by default (decision M11).** The NS door-close lead (20 s before the published departure) applies to the personal model only when the profile's `respectDoorCloseLead` is on. Pass 1 and fallbacks always keep it. A transfer that needs boarding after the whistle always shows the *boards after the whistle* risk driver.
8. **Honesty.**
   - Aggressive options always carry their fallback and risk.
   - When risk can't be estimated, it is `unknown` (`pMake = null`), never a silent guess.
   - Aggressive options are labelled as a Sprinter estimate, not NS information.
9. **Privacy (decisions D16, D19, D20).**
   - The server computes the routes and may see them; it keeps searches in memory only while answering.
   - Data is per account: every outcome, profile, setting and learned correction belongs to one account, and every query is scoped by account (another account's id answers 404). It is stored on the server, in its data volume only (`sprinter.db`).
   - Never log journey contents: access logs record route templates only, never bodies, query strings, tokens or usernames; the audit log records time, actor, action and target only. Journey details go in POST bodies, not URLs. The admin routes show account metadata, never journeys.
   - Self-service: an account can export all its data and delete itself (hard delete); accounts inactive for 18 months are deleted.
10. **Data etiquette.**
    - OVapi: ≤1 request per feed per minute, conditional GET, User-Agent contact string from `.env`, back off on 429.
    - NS API: only via the server, cached.
    - NDOV (NS IFF): only through `make ns-change-times`, run by a maintainer who signed the GOVI agreement (`SPRINTER_NDOV_AGREEMENT=signed`), with a generic User-Agent (the OVapi contact is not sent). Nothing else (worker, API, image build, CI, tests) contacts NDOV.
    - Never scrape consumer apps or websites.
11. **Licences.**
    - GTFS-NL is CC0, but its `shapes.txt` is ODbL and ticketing files are NC-ND, so they are excluded from fixtures and snapshots.
    - Rijden de Treinen is CC BY 4.0 (attribution). OSM is ODbL (attribution).
    - NDOV-derived data (NS IFF) is published only under CC0 1.0 (GOVI agreement art. 3.1), in `data/official/`. Never mix it into ODbL files such as the station maps in `data/stations/`.
    - NS forbids its logo in our app.
12. **Hand-written YAML** (cases, overrides) is loaded with `sprinter_contracts.yamlio` (no YAML 1.1 sexagesimal numbers or yes/no booleans). Never use `yaml.safe_load` for those files.
13.  Explain TS changes in plain prose. Keep their touchpoints language-neutral (YAML cases, `make` targets).
14. **Organisation policy:** when writing code, apply the `pmc-secure-coding` skill. Pin dependencies (`uv.lock`, `package-lock.json`, exact versions) and pin Actions to commit SHAs.
