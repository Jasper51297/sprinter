# Decisions

This is the decision record. It keeps the project brief's appendix (decided items, open questions,
out of scope) and logs each decision with its date and reason. When a decision changes, add a
new entry; don't rewrite history.

## From the brief (before planning)

- **PWA, not native.** Fastest iteration, and it can be verified automatically in a browser.
  Revisit if live mode needs background location or better notifications than the web gives.
- **Train + metro for v1.** Platform-to-platform running is overwhelmingly a station problem.
  Tram, bus and ferry are v2. The data layer makes adding them configuration (a `ModeConfig`
  row), not a rewrite.
- **Engine separated from UI.** The engine is the hard, checkable part. Keeping it pure makes it
  testable and lets parallel development happen.
- **Out of scope:** ticketing, fares, OV-chipkaart; any claim that a connection *will* be made.
  The app presents bets, with their odds and their downside. It never promises.

## Decided 2026-12-11 (planning session)

### Architecture

| # | Decision | Why |
|---|---|---|
| D1 | **Python** for the server, feed worker and all data builders; **TypeScript** only for the routing engine, the verification harness and the PWA. | The user prefers Python. Offline search requires the engine to run on the phone, and phones only run JS. *Superseded by D15 (2026-12-12): routing now runs on the server, in Python.* |
| D2 | Pydantic models are the single source of truth for every Python↔TS boundary (snapshot, station artefacts, delay model, overlay, live state, YAML cases). JSON Schema and TS types are generated from them, and CI fails on drift. | Two languages must not drift apart silently. |
| D3 | Self-hosted **Docker Compose**, published through the user's existing **Nginx Proxy Manager**. | User preference. Supersedes the brief's Cloudflare Worker suggestion. |
| D4 | The service is internet-facing, so every `/api` call needs a **device token**: hashed in `.env`, compared in constant time, failed attempts throttled. The PWA is served same-origin, so there is no CORS. | Protect the NS quota and the service itself. *Superseded by D17 and D18 (2026-12-13): accounts with passkeys and session cookies; the device token only claims the first admin account.* |
| D5 | Private **GitHub** repo; GitHub Actions for CI (lint, type, test, verify, dependency audit) and later the nightly timetable check. Actions are pinned to commit SHAs. | User choice; supply-chain hygiene. |
| D6 | Snapshot format: **Arrow IPC** (written by pyarrow, read by apache-arrow JS). | Columns load as typed arrays on the phone; standard cross-language format. *Since D15 the snapshot is read on the server (pyarrow), not on the phone.* |
| D7 | Routing: **McRAPTOR over platform-level stops**. Criteria: arrival time, transfers, worst-transfer slack band. Risk probabilities are computed *after* the search. | Transfer time depends on the platform pair, so labels can't live at station level. Keeping probabilities out of the search keeps search correctness independent of the risk model. |
| D8 | **Two passes, then diff.** Pass 1 uses NS-style rules (IFF per-station change time + train-to-train exceptions). Pass 2 uses the personal model. "Aggressive" = uses ≥1 transfer infeasible under pass 1. | From the brief. Pass 1 doubles as a correctness check against NS's planner. |
| D9 | **Fallbacks are computed with the conservative model.** | The downside of a bet must be dependable, not another gamble. |

| D10 | The GTFS → snapshot builder was moved forward from the Phase 3 data stream into Phase 2. | `make verify` needs real fixture snapshots to run cases end to end. |
| D11 | **Complex = interchange.** A metro-only stop area joins the nearest rail station within 250 m, and same-named areas within 250 m merge. The merged complex keeps the NS station's id, name and code. | GTFS-NL splits 16 train/metro interchanges into separate stop areas (e.g. Rotterdam Centraal 51 m apart, Den Haag Centraal 165 m). The nearest non-interchange metro stop is 446 m away, so 250 m separates them cleanly. Without merging, no train↔metro transfer could be planned there. |
| D12 | Until the engine lands, `make check` and CI accept PENDING results (`--allow-pending`). Case ERRORs and FAILs always fail. Plain `make verify` stays strict. | Keeps `main` green while still catching broken cases today. Remove in Phase 4. |

| D13 | The NS baseline comparison (definition of done #3) runs in every `make verify` and is **reported, not enforced**, until NS's per-station change times (IFF, needs NDOV/GOVI registration) are loaded. First result, 2026-12-11: 41 of 50 pairs agree within one itinerary; 5 differences are changes we accept and NS refuses (180 s default instead of NS's station times); **0 cases where NS reaches the destination earlier** (no missed connections). Itineraries are compared by departure, arrival and number of transfers; combined trains run under two numbers with identical times. | Enforcing now would keep CI red for a known data gap, not an engine fault. |
| D14 | The engine has landed, so `make check` and CI run `make verify` strictly (no `--allow-pending`). | Completes D12. |

### Transfer model and profiles (the user's calls)

| # | Decision |
|---|---|
| M1 | **Profile defaults** (all editable and calibrated over time):<br>• flat pace (m/s): relaxed 1.3, brisk 1.8, running 3.2, sprint 4.5<br>• stairs ↑ (vertical m/s): 0.25 / 0.35 / 0.55 / 0.75<br>• stairs ↓ (vertical m/s): 0.30 / 0.45 / 0.60 / 0.70<br>• escalator: stand / walk +0.7 / walk +1.0 / run +1.3 m/s on top of the belt<br>• alighting: 20 / 12 / 8 / 5 s |
| M2 | **Boarding is split:**<br>• an **operator door-close lead**: NS 20 s; other operators default to 20 s until verified<br>• plus a **personal reserve**: 10 / 5 / 3 / 0 s<br>The effective totals are 30 / 25 / 23 / 20 s. *Changed from the originally chosen 30 / 20 / 15 / 10 s* because NS states that after the whistle (15–20 s before the published departure) boarding is no longer allowed. The engine never plans boarding after the whistle. |
| M3 | **Ranking:** show every physically possible option, ranked by expected time saved. Options with unknown risk are listed after known ones. Each profile may set a confidence floor (default none). *Refined by M12 (2026-12-12): bets that save no time are not shown.* |
| M4 | **Vertical movement:**<br>• escalator = entry delay + length ÷ (belt + own speed)<br>• lifts only when no other path exists, and then risk is `unknown`<br>• crowding is not modelled up front; it is learned per station and time of day from logged outcomes |
| M5 | **Safety: warn only.** Profile pace applies everywhere, and flagged segments (crowded or narrow platform, pedestrian level crossing) are shown prominently. The walking graph contains only mapped, legal pedestrian ways, so routes never cross tracks. |
| M6 | **Vehicle position:** an optional field in the contracts now. v1 assumes "best door" and says so in every breakdown. v1.5 uses NS composition data, without NS coach images (NS forbids its logo). |

| M7 | **Ticket gates:** NS ↔ metro transfers get a fixed **+10 s** for checking out and in at the gates. It is a separate term in the breakdown and listed as an assumption. Calibration refines it. (2026-12-11) |
| M8 | **Model gaps are closed by calibration from your logs**, not by hand-tuning. Your golden cases' `observed` outcomes (e.g. Rotterdam 6→14: ~10 s spare where the model says ~41 s) are the first calibration data. Where you sit in the train is modelled from v1.5. (2026-12-11) |
| M9 | **Live mode GO** when slack ≥ 30 s; TIGHT from 0–30 s; NO-GO below 0; STALE when data is older than 60 s (never GO). (2026-12-11) |
| M10 | **Default profile for new searches: Running.** (2026-12-11) |
| M11 | **The whistle rule is optional, per profile, and off by default** (supersedes the last sentence of M2). With it off, the personal model drops the operator door-close lead, so a plan may count on boarding up to the published departure. With it on, the lead applies and calibration can never shorten it. Pass 1 (the official-style baseline) and every fallback keep the lead, so the downside of a bet stays reliable. Honesty: a transfer that is only feasible by boarding after the whistle carries the risk driver *boards after the whistle* (NS does not allow it; the doors may already be closing). (2026-12-11) |

### Decided 2026-12-12 (the user's calls)

| # | Decision | Why |
|---|---|---|
| D15 | **Routing runs on the server, in Python.** The phone no longer downloads the timetable or searches; it is a thin client of the API and needs a connection. The TypeScript engine is ported to `server/src/sprinter_engine` (numpy + numba for the search loops) and must match it exactly (`make engine-parity`) before `web/engine` and `web/verify` are deleted. Supersedes D1's reason for TypeScript and the offline-first design. | The server has a better connection and more processing power; offline use is not needed; Python is the user's language. |
| D16 | **The outcome log, history and calibration are stored on the server** (SQLite in the data volume, behind the device token). The server may see the routes it computes; it still never logs journey contents. Profiles and the token stay on the phone and are sent with each request. Supersedes "journey history, outcome logs and calibration stay on the phone". | Search runs on the server, so calibration belongs there; nothing is lost when the phone is reset. *Superseded in part by D19 (2026-12-13): profiles, outcomes, calibration and settings belong to an account; "behind the device token" and "profiles and the token stay on the phone" no longer hold.* |
| M12 | **Bets that save no time are not shown**: an aggressive option whose saving is ≤ 0 (an official option leaving no earlier arrives as early) is dropped. Refines M3. | Leaving earlier on a riskier connection to arrive at the same time gains nothing; about 40 % of Running-profile bets were such noise. |
| M13 | **The learning loop trusts outcomes slowly.** A correction for one platform pair (and time-of-day bucket) reaches half its full size after about 10 outcomes there: it is shrunk toward 0 with a prior worth ~10 outcomes. Your personal speed factor learns from all outcomes together, so it moves sooner. | One rushed or slow day must not move a pair's estimate; the speed factor has far more data. |
| M14 | **Corrections go both ways, within caps.** The learning loop may make transfers longer *and* shorter, so it can reveal bets the model hides. The speed factor stays within 0.7×–1.4× and a pair's correction removes at most 30 s. Fixed terms (getting off, ticket gates, the door-close lead when the profile respects it, the reserve) are never shortened. | The model should learn where you are faster as well as slower, but a few outcomes may not turn it into something reckless. |
| M15 | **Older outcomes fade: half weight after one year.** | Fitness and stations change, but most platform pairs see only a few outcomes a year. |

### Decided 2026-12-13 (accounts; the user's calls)

| # | Decision | Why |
|---|---|---|
| D17 | **Accounts with open sign-up.** Anyone with the URL can create an account, in the sign-up mode the admin chooses: `open` (default), `invite` (an admin-issued single-use invite link is needed) or `closed`. No sign-up is possible until the first admin account exists. That account is created by a *claim* with the existing device token (D4) while no admin exists; it takes over the single-user outcome log and learning setting, and afterwards the server refuses the token everywhere. Sign-up is limited to 3 per client address per hour, 20 per day overall and 200 accounts (the admin can change the three caps). A username is 3–24 characters `a–z 0–9 _ -`, unique without regard to case, not on a reserved list; no e-mail address or real name is asked. The privacy notice must be accepted. Supersedes D4's single device token. | Several people should be able to use Sprinter, each with their own tuning, without the operator handing out tokens. The limits bound abuse of a public sign-up form; the claim moves the existing data without loss. |
| D18 | **Passkeys and cookie sessions.** Sign-in uses WebAuthn passkeys: discoverable credentials, user verification required, attestation `none`, several passkeys per account, username-less sign-in. Fallbacks: 8 single-use recovery codes shown once at sign-up (hashed with scrypt), and single-use recovery links an admin issues (valid 24 h). Both give a *recovery-only* session that can do one thing: register a new passkey. Recovery attempts are throttled per client and per account. Sessions live in a `__Host-sprinter` cookie: 256-bit random, stored as its SHA-256, HttpOnly, Secure, SameSite=Strict, Path=/; 30 days idle, 180 days at most; a new token at every sign-in. CSRF defence: SameSite, the same-origin check, and `application/json` on every state-changing request. | No password to steal, reuse or phish; a passkey is bound to the site's origin. Username-less sign-in cannot be used to test which usernames exist. An HttpOnly cookie keeps the session secret out of reach of JavaScript. |
| D19 | **Profiles, outcomes, calibration and settings are per account.** Every query is scoped by account; another account's record answers 404. Searches and re-estimates send a `profileId` and the server fills in the account's stored profile, so the profile and its learned corrections (kept per profile id) cannot disagree. Each account's outcome log is fitted on its own, with the debounce and back-off of the learning loop per account. Accounts without calibration share the uncalibrated engine; calibrated engines are kept in a bounded LRU of 4 by default (measured on a 5-day snapshot: one calibrated engine holds about 41 MiB, 58 MiB with a realtime timetable, and is built in about 25 ms plus 220 ms for its timetable index on its first search). Accounts can export all their data and delete themselves (hard delete). Accounts with no sign-in for 18 months (configurable) are deleted. Supersedes D16's "profiles and the token stay on the phone". | Each person's tuning must stay their own: one person's outcomes may not change another's plans. Profiles stored with the account follow it to a new phone. Storing other people's travel history makes export, deletion and a retention limit part of the service. |
| D20 | **An admin role, managed in the app.** Admin routes need the admin role plus a passkey step-up within the last 5 minutes. Every admin action is written to an audit log (time, actor, action, target; never journey contents). The admin screen shows account metadata only (username, created, last active day, counts, flags), never journeys or outcomes. Admins can disable, enable and delete accounts, grant and revoke the role (at least one admin always remains), issue recovery and invite links, set the sign-up mode and caps, and read the audit log. | The operator needs to manage sign-up and abuse without seeing anyone's travel history. A stolen session alone is not enough to act as admin. |
| D21 | **Accounts under load (review fixes, 2026-12-13).** The learning loop fits only in one background worker, one fit at a time and at most one queued per account; requests never fit (a search waits up to 10 s for its account's first fit, the status and the calibration view do not wait or build an engine). The server keeps a small fit summary per account and full fits for 8; calibrated engines share the engine in service's timetables (about 15 MiB each instead of 58 MiB) and only searches keep them. One import and one export run at a time on the server; imports are parsed record by record, exports and the outcome list are paged. Per-account limits cover writes, reads, exports and passkey ceremonies; accounts hold at most 20 sessions and 10 passkeys; recovery counts an attempt before it hashes, one at a time per address, with at most 2 scrypt hashes in the process. The image sets `MALLOC_ARENA_MAX=2`. | Two independent reviews measured 2.5–3 GiB with one or thirty accounts opening the app after a restart or a new timetable, 1 GiB idle with 30 full logs, and 0.6–1.2 GiB from concurrent imports, exports and recovery attempts, against a 1 GiB container; after the changes the container stays at or below 695 MiB in the same scenarios. |
| D22 | **Accounts under load, second pass (2026-12-13).** Each account's latest fit is stored in the database and planned with at once after a restart or a new timetable while the worker fits again; only an account with nothing known waits for its first fit, one request per account, on the event loop, for at most 2 s (the calibration view likewise). Ceremonies without a session keep nothing on the server: the challenge is an HMAC-signed token under a per-process key, and only spent challenges are remembered. The per-username recovery count fails open; the limiters that fail closed count IPv6 /64s also under their /48 and track 25,000 keys. Each account gets a share of the NS budget (20 of 60 calls a minute). Account deletion removes the account row first, its outcomes after. | A recheck measured 6–12 s searches and 20 of 30 calibration views refused after a restart, a threadpool held by waiting searches (8 s stalls of unrelated requests), a sign-in challenge store that 2,500 /64s filled for everyone, and a per-username table that made-up names could close; after the changes searches after a restart plan calibrated within 2–4 s and no request waits in the threadpool. |

### Risk

| # | Decision |
|---|---|
| R1 | Rail risk comes from the **Rijden de Treinen archive** (per-stop delays since 2019, CC BY 4.0). It provides empirical arrival-delay histograms with hierarchical pooling, plus platform-change probability. This resolves open question 1 (heuristic vs probabilistic) in favour of probabilistic for rail from day one. |
| R2 | Metro risk is `unknown` until the worker's own archive holds ≥4 weeks per line. The archive starts as soon as the worker runs. |
| R3 | Heuristic station geometry with no logged outcomes gives risk `unknown`. |
| R4 | Published times have 1-minute resolution, which enters the model as an explicit ±30 s uniform term. |

### Open questions from the brief: status

1. *Risk model*: resolved by R1–R4.
2. *How aggressive is the default*: resolved by M3.
3. *Escalators and lifts*: resolved by M4.
4. *Vehicle position within the train*: noted in the data model (M6); planned for v1.5.
5. *Crowding*: learned correction (M4). NS trips also expose an in-train `crowdForecast`, which may serve as a weak signal later.
