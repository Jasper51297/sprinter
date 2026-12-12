# The Sprinter app (PWA)

The app lives in `web/app`. It is an installable web app (PWA): open it once in the phone's
browser, choose "Add to Home Screen", and it then starts like a native app and keeps working
without a network. This page describes what each screen does and the rules behind it.

The app searches on the phone. It downloads the timetable snapshot, station maps and delay model
from your Sprinter server (with your device token), runs the TypeScript routing engine
(`web/engine`) on them in a Web Worker, and applies the server's live delays when online. When
no timetable has ever been downloaded (no token yet, or the server never reached), a
**FakeEngine** answers with demo data and an amber "Demo data" banner is shown on every screen.
See "Which engine runs" below.

## Running it

| Command | What it does |
|---|---|
| `make app` | Builds the app into `web/app/dist`. The API serves a build at `/` when `SPRINTER_STATIC_DIR` points at it; the Docker image builds its own copy. |
| `make e2e` | Builds it and runs the browser tests (offline search, live mode, realtime overlay in searches) in a mobile Chromium (Playwright's Pixel 7 profile). Installs Playwright's Chromium if it is missing. |
| `cd web && npm run dev -w @sprinter/app` | Development server with hot reload. `/api` and `/data` are forwarded to a local server on `127.0.0.1:8000` (`make serve-api`). |
| `make check` | Also covers the app: lint, types and the unit/component tests. |

## Screens

### 1. Search

From and to are typed into two station fields. Typing part of a name ("rotterdam c") or the
station code ("ut") shows up to eight matching stations; tap one. The list comes from the
timetable snapshot's stations (complexes), so it works offline. A button swaps from and to.
"Leave now" is the default; "Leave at…" lets you pick a date and time, always in Amsterdam
time. Under that is the profile chip row (Relaxed, Brisk, Running, Sprint). A fresh install
starts on Running (decision M10); the chosen profile is remembered. The Search button sits at
the bottom of the screen, within reach of your thumb.

A search covers departures in the next hour with at most three changes (`SEARCH_WINDOW_S` and
`MAX_TRANSFERS` in `web/app/src/state.tsx`).

Under the time choice the screen shows which days the timetable on this phone covers
("Timetable on this phone: Sat 12 Dec – Wed 16 Dec."; the server's `SPRINTER_SNAPSHOT_DAYS`,
default 5). The date picker is limited to those days, and a departure outside them is refused
with that range, so a search never quietly finds nothing. With "Leave now" that only happens
when the phone has not downloaded a timetable for days. Demo data has no such limit.

### 2. Results

At the top, one line says whether live data was applied to this search:

- **"Live delays applied: times include delays, cancellations and platform changes known when
  you searched (live data 40 s old)."** When an older overlay had to be used because it could
  not be refreshed, the line adds "It could not be refreshed (offline)." (or another reason).
- **"Planned times only (offline): delays, cancellations and platform changes are not
  included."**, in the warning colour, with the reason in brackets (see "Realtime in searches").

**Refresh** asks the same question again (same stations, departure time and profile) with fresh
live data. Below that come two clearly separate lists:

- **Official-style options**: the connections an official planner would show, using NS change
  times. One line each: departure → arrival, duration, number of changes, trains.
- **Sprinter bets**: the tighter connections an official planner leaves out. A bet that saves
  no time against an official option is not shown (decision M12). Every bet card shows:
  - the time saved if you make it;
  - the slack in seconds and its band (under 30 s, 30–60 s, 1–2 min, 2 min or more);
  - the chance of making it, or **"Chance unknown"** when Sprinter cannot estimate it honestly.
    An unknown chance is never shown as a number;
  - what missing it costs compared with the official option, or "Cost unknown";
  - the expected saving (chance-weighted gain minus loss), or "Unknown (chance unknown)";
  - a green **Free bet** badge when missing it costs nothing compared with the official option;
  - any safety warning on the way;
  - when a change only works by boarding after the whistle (your profile does not respect it,
    decision M11): "You'd board after the whistle: NS doesn't allow this and the doors may
    already be closing.". This only appears on tight changes in bets; a change that meets NS's
    change time never carries it;
  - the label **"Sprinter estimate — not NS information"**.

Bets are ranked by expected saving. Bets whose chance is unknown come after all bets with a
known chance, ranked among themselves by the time saved (decision M3). If your profile has a
confidence floor, bets with a known chance below it are hidden and the screen says how many.

Tapping an option opens it leg by leg: each train with times and platforms, and each change with
its platforms, available time and slack. Every change has a "Transfer details" button. Tight
changes also show the chance and a "Live mode" button, and a bottom button goes live for the
tight change with the least slack.

### 3. Transfer detail

One change, in full:

- the platform pair (for example "platform 11a → platform 5a"), and the estimate label on a bet;
- when the change only works by boarding after the whistle (decision M11), the warning
  "You'd board after the whistle: NS doesn't allow this and the doors may already be closing."
  The same sentence appears on the bet card, in the itinerary and in live mode;
- **safety warnings**, in an amber box (crowded, narrow platform, level crossing), before the
  numbers. Sprinter only warns; it never slows your pace down for them (decision M5);
- available time, the time you need, the slack, the pace you would need on the flat (m/s and
  km/h), the chance (tight changes only), and the official change time (or "Change not allowed
  by official rules");
- **where the time goes**: getting off, along the platforms (best-door assumption), walking or
  running, stairs/escalators/lifts, ticket gates (10 s between train and metro, decision M7),
  the operator's door-close lead (counted only when your profile respects the whistle, then
  marked "operator rule, never reduced"; otherwise 0 and marked "not counted"), your reserve and
  the learned correction, with the total and its uncertainty (1 σ). The app does not pass
  calibration data to the engine, so the learned correction is 0;
- **the way**: each path segment with its length, climb or descent and any warning, and whether
  the path comes from OpenStreetMap, OpenStreetMap checked by hand, or is estimated;
- what the chance depends on (tight changes only), what happens if you miss it (the fallback),
  and every assumption.

At the bottom: Live mode (tight changes only) and Log outcome.

### 4. Live mode

A full-screen view meant to be read at arm's length while running:

- a huge **GO**, **TIGHT**, **NO-GO** or **STALE**, on a green, yellow, dark red or grey
  background (all colour pairs have a contrast of at least 7:1; a test checks this);
- a countdown to the moment the doors close (the departure minus the operator's door-close lead),
  shown whatever your whistle setting;
- the currently assigned platform, marked "live", "planned" or "CHANGED";
- on NO-GO, a framed **Fallback**: the train to take instead and when you would arrive; on
  other verdicts the fallback is a single line;
- below: arrival and departure with their delays, the slack, how old the live data is, whether
  the screen is being kept on, and the "not NS information" label;
- Log outcome and Exit live mode.

While open, the app asks `POST /api/live` every 15 seconds for the trains of the change that
have a train number (same server, device token as bearer token, journey only in the request
body) and keeps the screen on with the Screen Wake Lock API. A 401 or 403 stops the polling; a
429 waits for the `Retry-After`.

**The verdict rules**, in order:

1. **STALE** when neither train has a train number, when there is no live data yet, when a train
   is missing from it, when it is more than 60 seconds old, or when a train lists no stop at the
   change station. STALE is never GO, whatever the numbers say.
2. **NO-GO** when either train is cancelled at the station, or boarding has ended: at the
   whistle when your profile respects it, otherwise at the departure itself.
3. If the onward platform changed, the walk is re-estimated for the new platform. Until that new
   estimate exists, or if none can be made, the best possible answer is TIGHT (NO-GO when there
   was not enough time even on the planned platform).
4. Otherwise: negative slack is **NO-GO**; slack under 30 seconds is **TIGHT**; more is **GO**.
   The slack is measured against **your own estimate** for the change (your profile, your
   whistle setting), also on an official option where the itinerary shows NS's change time.
5. If one side has no live data at all (a metro has no train number), the answer is at most TIGHT.
6. **Whistle warning** (decision M11): when your profile does not respect the whistle and the
   slack is shorter than the operator's door-close lead, or the whistle has already gone, the
   screen shows "You'd board after the whistle: NS doesn't allow this and the doors may already
   be closing." The verdict follows the same profile setting as the search.

The 30-second GO threshold and the 60-second staleness limit are constants in
`web/app/src/domain/live.ts`.

### 5. Logging outcomes and history

After a transfer, "Log outcome" then one of **Room to spare / Just made it / Missed it**: two
taps, and it is saved. Afterwards you can add how many seconds you had to spare (or missed it
by), or undo. Each record follows the `OutcomeRecord` contract: the transfer, your profile, what
Sprinter predicted (needed, available and the full breakdown) and the outcome.

The History screen lists your records, newest first. **Export JSON** saves an `OutcomeExport`
file; **Import JSON** reads one back (records you already have are skipped; files with unknown
fields or impossible values are refused). Nothing is ever uploaded: records live in the phone's
IndexedDB, and export/import happen only when you press the button. The app does not learn from
these records.

### 6. Profiles and settings

**Profiles**: the four profiles with every personal value editable: pace on the flat, stairs up
and down, getting off, your reserve, how you use escalators (and your speed on them), and an
optional confidence floor. Values outside sensible limits are refused with an explanation.
"Reset to defaults" restores decision M1. The operator's door-close lead itself (20 s for NS)
cannot be edited, but each profile has a switch **"Respect the NS whistle (no boarding in the
last 20 s before departure)"**, off by default (decision M11). Off, Sprinter may suggest a
change that only works by boarding after the whistle, always with the warning above. Official
options and fallbacks always respect the whistle, and their chance is the same whichever way the
switch is set. A stored profile without this setting counts as off. Edited profiles are stored
on the phone.

**Settings**:

- the **device token**, typed once and stored on the phone only. It is never shown again; you
  can replace or remove it. It is not part of the app's code;
- the age and source of the timetable, delay history and station maps, with their attribution;
- the app version, and an "Install the new version (reloads)" button when one is ready. The app
  never reloads itself, so an update can't interrupt live mode.

Every screen except live mode ends with the attribution: GTFS-NL (CC0), Rijden de Treinen
(CC BY 4.0) and © OpenStreetMap contributors (ODbL). There is no NS logo anywhere.

The header of every screen shows how old the data is (or the demo banner), ending with the live
data: "Live: 40 s old" for the overlay the latest search used (the age keeps growing until the
next search), "Planned times only (offline)" or another reason when it had none, and "Live: not
checked yet" before the first search after starting the app.

## Engine

The engine runs in a Web Worker so the screen never freezes during a search. The UI talks to it
through a small interface, `AppEngine` (`web/app/src/engine/api.ts`): stations, search, status,
and re-estimating a walk after a platform change. Results are the engine's own contract types
(`Itinerary`, `TransferLeg`, `Bet`, …) plus the names of the stations, platforms and trains they
mention.

- `real-engine.ts`: the adapter around the engine from `@sprinter/engine` (`web/engine`). Each
  search asks the overlay client for an overlay first (see "Realtime in searches").
- `fake-engine.ts`: the **FakeEngine** (demo only). It builds a small network with the engine's
  test DSL: four official-style options and four bets at a hub station (Utrecht, Rotterdam or
  Amsterdam): a cross-platform free bet, a tunnel change with stairs, an escalator and safety
  warnings, a change with no station map (chance unknown), and a bet where missing costs 22
  minutes. Walking times follow `docs/transfer-model.md` with your profile; delay risk is a
  made-up spread. It has no live data, so its results say "Planned times only (demo data)".
- `select-engine.ts`: the one place that decides which engine runs, and builds the real engine
  from the downloaded data.

**Which engine runs** (`web/app/src/engine/select-engine.ts`):
- **The real engine.** Used once a timetable has been downloaded: from the network, or from the
  offline cache when there is no connection.
- **The demo engine.** Used only when no timetable was ever downloaded (no device token yet, or
  never online), with the "Demo data" banner on every screen.
- **A corrupt download.** Shown as an error, never replaced by demo data.

The engine is created when the app starts, so after entering the device token for the first
time, reload the app once.

## Offline and data

- The app itself (pages, code, the worker, icons) is cached by a service worker, so it opens and
  searches without a network.
- The timetable snapshot, station maps and delay model are downloaded by the worker and kept in
  the browser's Cache Storage (`web/app/src/data/loader.ts`). When the network is unreachable,
  the cached copy is used and marked "offline copy". Every snapshot file is checked against the
  SHA-256 in its manifest before it is used or cached.
- Live data is never cached: the realtime overlay is kept in the worker's memory only (see
  "Realtime in searches"), and live-mode answers are not stored.

**Data the app uses.** These are the server's API routes (`server/src/sprinter_api/app.py`). Every
request carries the device token from Settings as a bearer token.

| URL | Content |
|---|---|
| `GET /api/snapshot/manifest` | `SnapshotManifest` (503 until the worker's first snapshot) |
| `GET /api/snapshot/<snapshot_id>/<file>.arrow` | the files the manifest lists; SHA-256 checked before use |
| `GET /api/stations` | a list of `StationArtefact` (all station maps) |
| `GET /api/delay-model` | `DelayModel` (503 until the first fit) |
| `GET /api/overlay` | `RealtimeOverlay` for searches (503 until the worker's first rebuild); see below |
| `POST /api/live` | `LiveRequest` → `LiveResponse` |

**Realtime in searches** (`web/app/src/data/overlay.ts`, in the engine worker). The server's
worker polls the OVapi feeds every 60 s and rebuilds the overlay when a feed has changed. It
lists only trips with a real change (delay, platform change, skipped stop, cancellation)
running from 30 minutes before to 3 hours after the overlay's `as_of`.

- **When.** Every search (and every Refresh) passes the phone's clock to the worker. An overlay
  already in memory is reused while it is at most 60 s old (by its `as_of`) and the server
  confirmed it in the last 60 s. Otherwise the worker asks again: a conditional GET
  (`If-None-Match`; a 304 keeps the overlay it has) with a 3 s timeout.
- **Privacy.** The request is the whole overlay: a GET without parameters, so it says nothing
  about your journey.
- **Checks.** The overlay's shape and value ranges are validated before use, like the snapshot
  manifest. It is ignored (planned times only) when its `snapshot_id` is not the loaded
  timetable's ("live data is for another timetable": usually the server has a newer timetable,
  which restarting the app loads), when its `as_of` is more than 10 minutes old ("live data too
  old"), or when it is more than 10 minutes in the future, which means the phone's clock is off
  ("live data unavailable").
- **Never blocks a search.** Offline, a timeout, 401, 429, 503, another HTTP error or invalid
  data: an overlay already in memory that still passes the checks is used, marked "not
  refreshed"; otherwise the search uses planned times and says why ("offline", "live data took
  too long", "device token refused", "live data unavailable"). Without a device token nothing is
  asked. After a 401 the worker asks no more until the app restarts (the token is read once, at
  start, and every refused attempt counts towards the server's lockout); after a 429 it waits for
  the `Retry-After`.
- **Everything the search computes.** The overlay goes into `engine.search`, which applies it to
  both passes (baseline and bets) and to every fallback of that search. The risk model treats
  realtime as known only when it covers the inbound arrival and is at most 60 s old (decision
  M9); older data falls back to history and is flagged.
- **Memory only.** Overlays go stale within minutes, so they are never written to Cache Storage,
  IndexedDB or the browser's HTTP cache (the request uses `cache: 'no-store'`, the server sends
  `Cache-Control: no-store`). A saved search keeps only its status ("live, 40 s old" or
  "planned, offline"), never the overlay.
- **Cost.** The first search with a new overlay rebuilds the engine's timetable view once; later
  searches with the same overlay reuse it.

## Security and privacy

- No secrets in the code or the build; no `VITE_*` variables at all. The device token is typed
  in at runtime and kept on the phone.
- The built page carries a strict Content-Security-Policy in a meta tag: scripts, styles,
  workers and connections only from the app's own origin, nothing inline. The server sends its
  own CSP header on every response, which adds `frame-ancestors 'none'` (see
  `docs/security.md`).
- No third-party servers, fonts or CDNs; no analytics; no location.
- Everything shown is escaped by React; the code never inserts raw HTML (lint enforces this).
- Live answers and imported files are validated before use.

## Tests

- **Unit and component tests** (`npm test` in `web/`; `make test` and `make check` run them with
  coverage): ranking, the live verdict rules, outcome records and import validation, profile
  limits, time zone handling (including DST days), timetable coverage, the FakeEngine's numbers,
  snapshot download with hash checks (against the cross-language contract sample), the polling
  client, local storage, colour contrast, the whistle warning, and the screens themselves
  (search → results → transfer → log → history; live GO/NO-GO/STALE; profiles; settings;
  import).
- **Realtime in searches** (`data/overlay.test.ts`, `engine/select-engine.test.ts`,
  `engine/real-engine.test.ts`, `domain/realtime.test.ts`, `screens/realtime.test.tsx`): the
  overlay is a plain GET without parameters; reused within 60 s; a 304 reuses the held overlay;
  a delayed train changes the result, a cancelled train moves the fallback; a mismatched
  snapshot and an `as_of` over 10 minutes old are ignored; timeout, offline, 503, 401, 429 and
  invalid data fall back to planned times; the header and results texts; Refresh.
- **Browser tests** (`make e2e`), against the production build: after one load, the app searches
  demo data with the network switched off, and its web app manifest is installable; live mode
  goes GO → NO-GO with the fallback → STALE against a simulated `/api/live`, with the clock under
  test control. A third test runs the real engine on the contract-sample snapshot served by
  mocked routes: a simulated `/api/overlay` makes IC 3570 five minutes late, so the official
  option reads 14:34 → 15:05 (planned 15:00) with "Live: 20 s old"; after Refresh with the
  overlay gone (503) and the held one over 10 minutes old, the result is back to 15:00 with
  "Planned times only (live data unavailable)". All three also check that the browser reports
  no CSP violations.
