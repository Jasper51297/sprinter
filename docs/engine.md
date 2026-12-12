# The routing engine (v1)

This explains, in plain prose, what `web/engine` does and why. It is written for reading
alongside `docs/transfer-model.md`, `docs/risk-model.md` and `docs/decisions.md`; you should not
need to read the TypeScript to follow it. File names are given so you can find each part.

## What goes in and what comes out

The engine is a pure function library: it never reads files, the network or the clock (decision
D1, CLAUDE.md rule 6). Everything arrives as arguments:

| Input | Where it comes from |
|---|---|
| Timetable snapshot | Arrow files built by Python (`docs/snapshot-format.md`) |
| Station artefacts (optional) | `data/stations/*.json`, one per station complex |
| Delay model (optional) | `data/models/delay-model.json` |
| Calibration (optional) | Your phone, from logged outcomes |
| Realtime overlay (optional) | The server, per search |
| Query | From, to, "depart after", window (e.g. one hour), mobility profile, max transfers |

You get back two lists: the **baseline** (what an official planner would show) and the
**aggressive** options (only the ones the official planner would *not* show). Every aggressive
option is a bet: chance of making it, time saved if you do, and where you end up if you don't.

Without station artefacts every platform pair uses the heuristic geometry; without a delay model
every risk is `unknown`. Neither is an error.

Building it: `createTransferModels(snapshot, stations, calibration)`,
`createRiskModel(snapshot, delayModel, calibration)`, then
`createEngine(snapshot, transferModels, risk)` (`web/engine/src/index.ts`). Calibration is read
only by the transfer and risk models; `createEngine` ignores a fourth argument, which the
`EngineFactory` contract still allows.

## The timetable as the search sees it (`search/timetable.ts`, `realtime/overlay.ts`)

The snapshot is a table of *stop events*: one row per stop of one trip on one date, with UTC
times. The search needs two more views of it.

- **Effective times and platforms.** A copy of the event times, platforms and boarding/alighting
  flags. Without realtime it equals the plan. With a realtime overlay:
  - a cancelled trip can be neither boarded nor left;
  - a skipped stop likewise;
  - delays propagate the GTFS-realtime way: a stop without its own update inherits the last known
    delay of an earlier stop; stops before the first update keep their planned times;
  - an `actual_platform_code` moves that stop to the platform with that code *in the same
    station*: the planned platform when its own code matches, else the only platform of the same
    mode with that code. An unknown or ambiguous code keeps the planned platform, marked
    "not confirmed" (never a silent pick);
  - each stop also records whether realtime *covers* its arrival: a delay given at that stop or
    at an earlier stop of the trip.
- **Patterns.** Trips that call at exactly the same platforms in the same order, with the same
  mode, and with the same boarding/alighting rules at every stop *after realtime* (a skipped or
  set-down-only stop makes a different pattern) are grouped, then sorted by time. The search
  relies on one rule: within a pattern, no trip overtakes another. If two trips in a group do
  overtake (an IC passing a Sprinter on the same platforms), the group is split. Then "the first
  trip I can still catch" is also the first one to arrive anywhere further along, and it lets
  you off wherever a later one would.
  - Patterns are numbered by their first departure, so each platform's list of patterns is in
    time order. Each trip also records its earliest and latest departure. Both serve the time
    range below.

Everything is stored in flat number arrays, because the same code must run fast on a phone.

## Transfer times (`transfer/`)

`docs/transfer-model.md` is the specification; the code follows it term by term.

- **Personal model (pass 2):** alight + walking on the platforms ("best door") + the fastest path
  for your profile + ticket gates (10 s between train and metro, decision M7) + the operator's
  door-close lead of the *onward* train (only if your profile respects the whistle; see below) +
  your reserve. Paths come from the station artefact; a pair missing from it (or no artefact)
  uses the heuristic table.
  - **Calibration** only rescales the movement (platform walk + path):
    max(0, α × movement + β). It can make the walk shorter or longer but never negative, so it
    can never eat into getting off, the gates, the door lead or your reserve.
  - **Time of day.** β can differ per time bucket (peak, off-peak, weekend). The model then uses
    the moment you would be ready if you started walking now *or* at a coming bucket mark,
    whichever is sooner: "ready = min over start ≥ arrival of (start + walk(start))". So arriving
    earlier never makes you ready later, which the search relies on (it only tries the first
    train of a line you can catch). A wait shows up in the calibration term, with an assumption
    saying how long and until when.
  - **Input checks.** A profile with a zero, negative or missing speed, a negative reserve or
    getting-off time, a mode configuration without an enabled mode, or calibration with α ≤ 0
    is refused with an error (`TransferInputError`), never turned into a plan. A transfer time
    that is not a number is never accepted by the search.
- **The whistle is a profile option (decision M11).** `respectDoorCloseLead` is off in all four
  default profiles (and in profiles stored before the option existed).
  - Off: your personal plans do not count the 20 s door-close lead. A transfer with less slack
    than that lead only works by boarding after the whistle, and always carries the risk driver
    `boards-after-whistle` ("You'd board after the whistle…"). Its chance is kept, so it stays
    ranked by expected saving.
  - On: the lead is counted, and nothing reduces it.
  - Either way, pass 1 (the official-style baseline) and every fallback respect the whistle:
    they use the conservative model, which does not depend on this option. Their *risk* does not
    depend on it either: for baseline and fallback legs the engine judges the change with your
    profile as if the switch were on (the slack, the `official-only` check, the pace).
  - The driver appears only on transfers that your personal estimate made possible (tight
    transfers in aggressive options). A change that meets NS's time is not a "board after the
    whistle" change, whatever its slack against your own estimate.
- **Conservative model (pass 1 and all fallbacks):** the official change rules for that platform
  pair, most specific first (trip + trip, then trip + any or any + trip, then the pair). Type 3
  means "not allowed". Type 0 or 1 naming a trip means "allowed as long as the onward train has
  not left". Type 2 gives a minimum. Without a rule: NS standard change time, or the ModeConfig
  defaults (rail 180 s, metro 120 s, between modes 300 s).

In the fixture timetable every official rule names both trips: 13,140 designated connections
(type 0) and 1,396 forbidden ones (type 3). No station has an NS standard change time yet, so
most rail changes default to 180 s.

## The search: McRAPTOR over platforms (`search/raptor.ts`)

RAPTOR works in **rounds**. Round 1 finds everything you can reach with one train, round 2 with
two (one transfer), and so on, up to "max transfers + 1" trains. Each round looks only at the
patterns that serve a station improved in the previous round.

**Labels.** "I can be on platform 14 of Rotterdam at 08:42, after 2 trains, with my worst transfer
so far having 15 s spare" is one *label*. It also remembers which train brought you there and
where you boarded it, so the journey can be reconstructed. Every platform keeps a small "bag" of
labels per round.

**Criteria (decision D7).**
1. Arrival time (earlier is better).
2. Number of trains, i.e. the round (fewer is better).
3. Worst transfer's slack band (0: ≥ 120 s spare, 1: 60–120 s, 2: 30–60 s, 3: 0–30 s).

A label is dropped if another *comparable* label at the same platform, in the same or an earlier
round, is at least as good on arrival *and* band. That is how the search stays small.

**When an earlier arrival is not simply better.** Normally arriving earlier on any train beats
arriving later on another. Not always:
- **Trip-specific official rules.** If NS designates a connection from train Y to train Z (rule
  type 0/1, or a type 2 minimum), arriving on Y can be worth more than arriving earlier on X. If
  NS forbids X → Z (type 3), arriving on X is worth less. So a label whose train has such a
  favourable rule is never dropped for another train's label, and a label whose train has an
  unfavourable rule never drops another train's label. The same holds for the trains being
  ridden in a pattern. When boarding, the search also tries later trains of the pattern that
  have a favourable rule further along, as long as they can still beat the destination's best.

  This protection is needed only briefly. An arrival at least the largest official change time
  earlier (about 5 minutes: ModeConfig, NS station times, type 2 minimums) can make every change
  a designated connection allows, with at least as much slack. So a privileged arrival is only
  kept next to arrivals less than that much earlier. The engine assumes this bound only for its
  own conservative model, and only when no rule forbids changes without naming the inbound
  train.
- **Mode.** Default change times and the ticket gates depend on the mode you arrive by, so
  labels of different modes are not compared.
- **Time of day.** Nothing to do in the search: the transfer model itself guarantees that an
  earlier arrival is never ready later (see Calibration above). An earlier version kept labels of
  different time buckets apart instead; that still missed journeys where an earlier train of the
  same line hid a later one (review round 2), so it was removed.
- **The window.** A journey leaving after the query window never makes one leaving inside it
  disappear (see below).

**Transfers are decided when boarding.** Labels sit on the platform where you got off. When the
search considers boarding a train at platform *q*, it looks at the labels on *every* platform of
that station (including *q* itself) and asks the transfer model how long the change takes:

- needed ≤ departure − arrival, or the train cannot be boarded from that label;
- boarding where `pickup = 1`, or getting off where `drop_off = 1`, never happens;
- staying on the same trip is never a transfer;
- transfers happen only between platforms of one station complex.

With the band criterion, the search also keeps a *later* train on the same line if it gives a
more comfortable change: "the 08:05 with 15 s spare, or the 08:20 with 3 minutes spare".

**One run per departure (range query).** For a one-hour window, the search runs once for every
departure from the origin in that hour, starting with the latest. Labels are kept between runs
(this is called rRAPTOR). A journey that leaves later and arrives no later makes an earlier one
pointless, so the earlier runs only add what is genuinely new.

One consequence matters for reading the results. Within a single run, the search can board a
train that leaves the origin *after* the window ends, because inside one run the departure time
is not a criterion. Such journeys are used as references for "time saved" (they are real
journeys) but are never shown, and they never hide a journey leaving inside the window: SPR 1
leaving at 08:50 and arriving 10:00 is shown even though IC 2, leaving at 09:10 (outside an
08:00–09:00 window), arrives at the same time. Every journey that leaves inside the window has
its own run, so for those the comparison by departure time is exact.

**Destination pruning.** Once something has reached the destination at 08:42, any label that
arrives somewhere at 08:42 or later, with no fewer trains and no better band, cannot lead
anywhere better and is dropped.

**Time range: more days in the snapshot cost a search nothing.** A snapshot holds several days
(5 by default), but a search only looks at the trains of its own time range:
- **Start:** a run never boards a train that leaves before the run starts. Per run, the search
  binary-searches each pattern for its first trip that still leaves at or after that moment
  somewhere. A train of the previous service date that runs past midnight is just a trip with
  its real (epoch) times, so it is included exactly when it still runs.
- **End (the journey horizon):** no train is boarded that leaves more than **24 hours after
  the end of the query's window** (`JOURNEY_HORIZON_S`). For a fallback the 24 hours count from
  the arrival where the connection was missed. A pattern with no trip inside the range is not
  scanned, and a platform's patterns are not even looked at past the first one that starts
  after the horizon.

Why 24 hours cannot hide a useful journey: no shown journey needs a train more than a day
later. Within the horizon every in-window journey a 1- or 2-day snapshot would find is still
found, including the overnight ones (the last train tonight, the first one tomorrow morning).
The 24 h limit only matters for a query whose only way on is more than a day away; such a
query now gets no journey instead of one that waits more than a day.

## Two passes and the diff (`engine.ts`, decisions D8 and D9)

1. **Pass 1 (baseline)** uses the conservative model and ignores the slack band, like an official
   planner: any change the rules allow is fine. Its journeys that leave inside the window are
   the `baseline` list.
2. **Pass 2 (personal)** allows a change when *either* your personal model *or* the official
   rules allow it, and uses the slack band as a criterion.

   Why "either"? Your profile can be slower than the official time. The relaxed profile needs
   about 205 s for a heuristic rail-to-rail change (225 s when it respects the whistle), where
   NS allows 180 s. With the personal model alone, pass 2 could miss connections pass 1 finds.
   With "either", pass 2 is never worse than pass 1, and the test suite checks that on random
   networks.

   A change that *only* the official rules allow (your model says it does not fit, e.g. a
   designated 2-minute connection for the relaxed profile) is not silently trusted: its risk is
   `unknown` with the driver `official-only`, it gets a fallback, and it makes the bet unknown.
   The driver says which official rule it was: "allowed by an NS-designated connection" or
   "meets NS's change time (N s)", followed by what your profile needs for the time available
   (or that your model has no walking path).
3. **The diff.** A pass-2 journey becomes an **aggressive option** when:
   - it leaves inside the window;
   - at least one of its transfers is *tight*, meaning the official rules would not offer it
     (available < conservative time, or the rules forbid it);
   - no pass-1 journey beats it (leaves no earlier, arrives no later, no more transfers);
   - it saves time (decision M12): an option whose time saved (step 4) is 0 s or less is not
     shown, because an official option leaving no earlier arrives as early. An option without a
     reference (time saved `null`) is shown.
4. **Time saved** is measured against the earliest arrival among baseline journeys that leave no
   earlier than this option. If there is none, the saving and the bet are `null`.
5. **Fallbacks (D9).** For every tight (or official-only) transfer the engine asks: if I miss it, standing on the
   platform where I got off at my arrival time, what is the best *conservative* way on? The
   missed train and the train I got off are excluded. The fallback is cached per transfer.
6. **The bet** (formula in `docs/risk-model.md`) covers all tight and official-only transfers in
   order:
   - the expected arrival is "miss the first, take its fallback" + "make the first, miss the
     second" + … + "make them all";
   - `expectedSavingS` = baseline arrival − expected arrival, unknown if any probability or
     fallback is unknown;
   - `freeBet` means every fallback arrives no later than the baseline.

   It is computed as differences from the baseline arrival, because epoch seconds are large
   numbers and subtracting two large sums would lose precision.
7. **Ranking (M3).** First the options whose risk is known, by expected saving. Then the unknown
   ones, by saving if made. A profile's confidence floor hides known options below it; unknown
   options are never hidden by it, only listed last.

Every transfer in every itinerary carries:
- the time **needed** and its breakdown. For baseline transfers that is the official time. For
  aggressive itineraries it is whichever model allowed the change (the personal one for tight
  transfers);
- the official time (`conservativeNeededS`), **slack**, risk, and the **pace you would need** to
  use up exactly the available time;
- `personalNeeded`: your own personal estimate (with your whistle setting), or `null` when your
  model has no path. Live mode uses it, so the countdown follows your own pace even on a
  baseline change.

## Risk (`risk/`)

`docs/risk-model.md` is the specification. In short:

- Risk is **unknown** (`pMake = null`) in these cases:
  - no delay model is loaded;
  - the inbound train is a metro;
  - the geometry is heuristic and nothing is logged for that platform pair;
  - the only path needs a lift (decision M4).
- Otherwise the chance is P(inbound delay + model error ≤ slack):
  - the delay comes from the most specific histogram with at least 30 samples;
  - the histogram is read as **whole minutes**, as the archive records them: a 60 s bin is a
    point mass at its lower edge ("on time" = 0), a wider bin an even spread over the whole
    minutes it contains. The chance is an exact sum over those minutes (no integration);
  - the model error is normal, with variance σ² + 300 s² (the ±30 s rounding of minute times,
    the one place where rounding enters).
- **Live mode:** only when the realtime update covers the inbound arrival at this stop (a delay
  given there or earlier on the trip) and is at most 60 s old (decision M9). The available time
  already uses realtime times, so the delay is inside the slack, and the chance is
  Φ(slack / √(σ² + 30²)). Older data falls back to history and is flagged `realtime-stale`; a
  platform code that could not be resolved keeps `platform-not-confirmed`.
- Bands: ≥ 0.9 high, ≥ 0.7 medium, else low.
- Drivers are listed most important first: `boards-after-whistle` or `official-only` when they
  apply, then inbound delay or model uncertainty (whichever has the larger variance), then
  platform-change likelihood, unconfirmed platform, stale realtime, and the official rule (not
  allowed / onward may wait).

## Why wasn't my connection found? (`explainTransfer`)

`make verify` asks the engine to explain each golden case. The answers, in the order they are
checked:

| Diagnosis | Meaning |
|---|---|
| `found` | The transfer is in the baseline or aggressive results. |
| `trip-not-in-snapshot` | A train id is not in this timetable. |
| `no-path` | Unknown station; a train does not call there; a train does not let passengers off or on there; it is cancelled (realtime); or no legal walking path exists. |
| `infeasible` | Needed > available, with the full time breakdown of your personal model. |
| `outside-window` | The inbound train cannot be reached from the origin leaving inside the window, or the destination cannot be reached after the onward train. |
| `max-transfers` | A journey through this transfer needs more transfers than allowed (says how many). |
| `dominated-by` | A journey through it exists within the limits, but another option is at least as good (leaves no earlier, arrives no later, no more transfers). The better itinerary is returned. |
| `saves-no-time` | The journey through it is a bet, but an official journey leaving no earlier arrives no later, so the bet is not shown (decision M12). That official itinerary is returned. |

The last four come from two extra searches with the same pass-2 rules:
- **from the origin to "on the inbound train when it reaches the station"**, which gives the
  fewest trains needed and the latest departure. The inbound train is always tried there, even
  when an earlier train of the same line is catchable, and no other train's arrival can hide it.
  Otherwise the earlier train would be reported as "cannot be reached" instead of
  `dominated-by`;
- **from "just got off the inbound train" onwards**, boarding only the expected onward train
  first.

## How correctness is checked

- **Unit tests** with the fixture DSL (`web/engine/src/testing/dsl.ts`) cover:
  - every diagnosis;
  - every change-rule type;
  - overnight trips and trips across service dates;
  - cancellations, delays, skipped stops and platform changes;
  - live risk, the bet formula and the whistle option (`whistle.test.ts`).
- **Regression tests for the independent reviews** (`review.test.ts` for round 1,
  `review2.test.ts` for round 2), one group per finding. Each case fails on the engine before
  the fixes (the reviewer's scripts, turned into tests).
- **A brute-force reference** (`engine.property.test.ts`) answers the same question by plain
  recursion over stop events:
  - "from every departure in the window, what is the earliest arrival with 1, 2, … trains,
    changing only where the official rules allow?";
  - no RAPTOR, no labels, no patterns.

  fast-check builds 1000 random networks per run, with trips anchored to each other's arrivals
  (so tight connections are common). They include trip-specific official rules, realtime
  overlays (delays, skipped stops, cancellations, platform changes), calibration, trips after
  midnight and on the next service date, and both whistle settings. The tests check that:
  - pass 1 finds **exactly** the reference's best journeys (departure, arrival, trains);
  - pass 2 finds every best journey of a second reference that changes wherever your personal
    model *or* the official rules allow (the exhaustive pass-2 reference);
  - pass 2 is never worse than pass 1 (earliest arrival, and every in-window pass-1 journey is
    matched or beaten);
  - every emitted transfer has needed ≤ available, and a personal estimate never needs less than
    getting off + gates + door lead (when respected) + reserve, whatever the calibration;
  - rides and transfers alternate, times move forward, and boarding and alighting are allowed
    where they happen;
  - the fast path of each transfer model equals its full estimate.

  `lines.property.test.ts` does the same on networks built from **lines** (several trains of
  one line a few minutes apart, so "the first catchable train" matters), with calibration whose
  β differs between peak and off-peak around 09:00. A second property there builds exactly the
  shape of review round 2's finding 1 (two trains of one line around the peak boundary) and
  fails on the engine before the fix. The reference search is shared in
  `web/engine/src/testing/reference.ts`.
- **More days, same work** (`days.test.ts`): one network replicated on 1 to 5 service dates.
  - A Monday query gives identical results with 1, 2, 3 or 5 days.
  - Its work counters (`diagnostics`: runs, rounds, labels and `boardings`, the trips the
    search tried to board) are identical with 2, 3 or 5 days. Tuesday lies inside the horizon,
    so a Monday-only snapshot can need less.
  - A query on the last day of 5 gives the same results and work as a snapshot of that day
    alone.
  - Just after midnight, the previous service date's last train is used.
  - The horizon edge: a train 24 h after the window is boarded, one a minute later is not.
- **Coverage:** 100% of `engine/src/transfer/**` (the gate), ≥ 90% of the engine overall.
- **`make verify`** runs the golden and negative cases on the frozen fixture timetables, through
  the Python engine (`make verify-ts`: the same through `web/verify`).
- **`make bench-ts`** times ten typical one-hour, four-transfer queries on the fixture snapshot
  with the TypeScript engine in Node (target under 300 ms per query; on the development machine:
  median 149–154 ms, slowest, Delft → Leeuwarden, 222–243 ms). `make bench` times the same
  queries on the Python engine (see "The Python engine" below).

## The Python engine (`server/src/sprinter_engine`)

The Python engine computes the same results as `web/engine` for the same inputs: every
itinerary, transfer breakdown, risk, bet, fallback and diagnosis, and every text in them. While
`web/engine` exists this is a constraint on changes: routing behaviour changes in both engines
or in neither, and `make engine-parity` (part of `make check` and CI) compares them.

### Where the code lives

| Module | Responsibility |
|---|---|
| `types.py` | Frozen slotted dataclasses for the snapshot, profiles, estimates, risk, queries, results |
| `profiles.py`, `time_ams.py` | Default profiles; Europe/Amsterdam local time, time buckets, bucket marks |
| `lru.py` | The bounded per-profile caches |
| `jsmath.py` | `Math.round` and number-to-text formatting with JavaScript semantics (used in every text) |
| `transfer/` | Path catalog, heuristic geometry, rules, calibration, validation, the personal and conservative models |
| `risk/` | Normal distribution, delay histograms, the risk model |
| `realtime/overlay.py` | Delays, cancellations, skipped stops and platform changes on the stop events |
| `search/timetable.py` | Patterns, rule flags and time ranges as numpy arrays (`TTArrays`) |
| `search/needed.py` | The transfer models as arrays for the search (`NeedArrays`) |
| `search/raptor.py` | The compiled McRAPTOR search |
| `search/journey.py` | Journeys from destination labels, Pareto filtering |
| `engine.py` | Two passes, the diff, bets, fallbacks, ranking, `explain_transfer`, `fallback_from` |
| `snapshot.py` | `TimetableSnapshot` from the tables `sprinter_data.snapshot.arrow_io.read_snapshot` returns; rejects unknown modes and trips that are not consecutive runs of stop events in trip order |
| `serialize.py` | Results as camelCase JSON; profiles, calibration and queries from it |
| `testing/` | The network DSL and the exhaustive reference search used by the tests |

Building it:

```python
from sprinter_data.verify.load import load_delay_model, load_snapshot, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import create_engine

snapshot = load_snapshot(path)                       # read_snapshot + snapshot_from_tables
models = create_transfer_models(snapshot, stations, calibration)   # stations, calibration optional
risk = create_risk_model(snapshot, delay_model, calibration)       # delay model optional
engine = create_engine(snapshot, models, risk)
result = engine.search(query, overlay)               # overlay optional
```

`create_engine` accepts only the transfer models made by `create_transfer_models`: the compiled
search reads their tables (`NeededTables`), not their methods.

### Purity

`sprinter_engine` does no I/O and reads no clock or randomness (CLAUDE.md rule 6). The callers
in `sprinter_data` load the files.

- Ruff's banned-api list applies to `src/sprinter_engine/**` only: `time`,
  `datetime.now`/`utcnow`/`today`, `random`, `secrets`, `numpy.random`; `os`, `pathlib`, `io`,
  `shutil`, `subprocess`, `socket`, `urllib`, `httpx`, `glob`, `fileinput`, `mmap`, `pickle`,
  `tempfile`, `logging`, `sys.stdin`/`stdout`/`stderr`; and numpy's file functions (`load`,
  `save`, `savez`, `savez_compressed`, `fromfile`, `memmap`, `loadtxt`, `savetxt`, `genfromtxt`,
  `fromregex`, `numpy.lib.npyio`, `numpy.lib.format`).
- A test (`tests/engine/test_basics.py`) parses the source and rejects calls to `open`, `input`,
  `print`, `exec`, `eval`, `__import__` and `breakpoint`, the methods `tofile` and `dump`, and
  `datetime64`/`timedelta64` with `"now"` or `"today"`.

### The compiled search

`search/raptor.py` holds the whole search in one numba function (`_kernel`) with every array
bound to a local variable once; the sections inside it are: a run from a seed, a round, scanning
a pattern, boarding, the change time of the pass's transfer model, adding a route entry,
alighting, creating a label and marking a station. The visiting order of labels, route entries
and patterns decides ties, and must stay as it is for the results to match.

- Search state lives in preallocated arrays. When one fills up, the search stops with an
  overflow code and runs again with four times the room; the search is deterministic, so the
  answer is the same.
- Movement times per platform pair are computed once per profile value (profiles are frozen
  dataclasses, so equal profiles share the cache) for every pair within a complex. This cache,
  the path choices, the calibration tables and the validated profiles keep the 32 most recently
  used profiles (`sprinter_engine/lru.py`).
- numba compiles the kernel in each process on first use and keeps nothing on disk: the first
  search of a process takes about 4 s on the development machine (compiling plus the timetable
  index), later ones the times below.

### Parity (`make engine-parity`)

`sprinter_data.parity` builds the datasets, writes a corpus per dataset, runs the TypeScript
engine on it (`web/verify/src/parity.ts`, `node`), answers the same corpus with the Python engine
and compares the two JSON answers.

- Datasets: the fixture snapshot with `data/stations` and the delay model; 24 random networks
  generated in Python, written as Arrow snapshots plus station JSON and a synthetic delay model;
  and, with `SPRINTER_PARITY_SNAPSHOT=dir`, one more snapshot (e.g. 5 days).
- Random networks (`sprinter_data/parity/networks.py`): trips anchored on each other's arrivals,
  mostly 20 s to 3 min later (tight changes); some trips repeated every 10 to 30 minutes, with
  the trips anchored on them; platform variants, metro, walks with stairs, escalators and lifts,
  official rules of every type, trips after midnight and on the next service date; platforms of
  about two thirds of the stations spread over up to 200 m (heuristic walks of varying length).
  Every eighth network runs on the Saturday and Sunday of the October switch to winter time,
  every eighth on those of the March switch to summer time, mostly between 22:00 and 03:00.
- Corpus per dataset (seeded, `sprinter_data/parity/corpus.py`):
  - transfer estimates (both models, the fast path, the required pace) and risk assessments,
    with and without a calibration that has time-of-day β, at times near bucket edges and, for
    the switch weekends, within 90 minutes of the switch;
  - searches (0 to 4 transfers allowed), `explain_transfer` and `fallback_from`: on their own,
    with the calibration, with a realtime overlay (delays, skipped stops, cancellations,
    platform changes, unknown codes), and with both. Random networks are searched mostly along
    chains of anchored trips, the fixture mostly between the benchmark's station pairs on
    Monday morning;
  - then, from the Python engine's answers: explanations of transfers the searches showed (with
    the same query, fewer transfers, a later start without window, or another profile) and of
    pass-2 journeys that an official journey matches on arrival (decision M12 hides such bets);
  - Profiles: the four defaults with the whistle off and on, and two edited ones.
- Comparison (`sprinter_data/parity/compare.py`): exact for texts, booleans, nulls, keys, list
  lengths and order, and every number that is whole on either side (times, trips, platforms,
  counts, bands). Other numbers may differ by a relative 1e-12 (1e-12 absolute near zero),
  because V8 and CPython's libm give exp, sin, cos, asin and erfc results that differ by one or
  two ulp for some inputs; `pMake` may differ by 1e-9. A ulp difference that changes a discrete
  value is reported.
- Size: 6,761 answers over 25 snapshots, about 25 s on the development machine: 1,902
  searches (177 with a bet, 63 with two or more, 328 allowing no transfer), 1,980
  explanations (697 `found`, 7 `saves-no-time`, every other kind but `trip-not-in-snapshot`),
  879 fallbacks, 1,000 estimates and 1,000 risk assessments.
- `make engine-parity-full` runs the same with 200 random networks (not in `make check`).

### Tests and speed

- `server/tests/engine`: the unit and regression tests of the engine, and hypothesis property
  tests (1,000 random networks: pass 1 equals the exhaustive reference, pass 2 covers its own
  reference and is never worse, every transfer fits, fixed terms are never reduced; 1,500 +
  1,500 line networks).
- Coverage (`make test-py`, also in CI): coverage cannot see inside compiled code, so the example
  tests of the engine (all but `test_properties.py` and `test_lines.py`) run a second time with
  `NUMBA_DISABLE_JIT=1`, which runs the kernel as plain Python, and add to the same data. The
  gates are 85 % for `server/src`, 90 % for `sprinter_engine` and 100 % (branches included) for
  `sprinter_engine/transfer`.
- `make bench` (Python), ten queries, median of five runs each, development machine:

  | Snapshot | Median | Slowest (Delft → Leeuwarden) |
  |---|---|---|
  | Fixture (2 days) | 75 ms | 106 ms |
  | 5 days (`SPRINTER_BENCH_SNAPSHOT=dir`) | 74 ms | 110 ms |

## Choices that are the owner's to revisit

These are implementation decisions where the specification left room. Each is easy to change.

1. **Pass 2 = personal *or* official.** This keeps pass 2 never worse than pass 1. A change that
   only the official rules allow is shown with the official time as "needed", but with risk
   `unknown` (`official-only`), so the bet is never overstated.
2. **Pass 1 ignores the slack band**, so the baseline list does not fill up with "same, but one
   train later for comfort".
3. **Generic type 0/1 rules** (naming no trip) carry no time and are skipped. Several rules at
   one level: the most conservative wins.
4. **Live risk still needs a delay model** (step 1 of the risk model is applied literally).
   Realtime counts as known only when it covers the inbound arrival at the transfer stop and is
   at most 60 s old (M9). Its age is measured against the query's departure time, because the
   engine has no clock.
5. **Calibration time bucket** = the risk model's bucket (weekday-peak / weekday-offpeak /
   weekend). β is taken at the moment you start walking (arrival, or a later bucket mark if that
   makes you ready sooner); σ at the inbound arrival. σ shrinks with the logged outcomes *in
   that bucket*. A
   pair's own `sigmaS` from calibration is not used (the specification does not mention it).
   Calibration rescales only the movement; the 10 s ticket gates (M7) are not calibrated, so a
   negative β can shrink the walk but never the gates.
6. **Fallbacks** exclude the missed onward train *and* the train you got off.
   `fallbackFrom(...)` (no inbound train known) uses the mode defaults, and the relaxed profile
   only to pick the walking path shown.
7. **A train that continues under another trip id** (stay seated) is treated as a transfer: the
   snapshot has no block ids yet.
8. **Trip-specific rules and dominance.** An arrival with a favourable official rule is kept
   alongside earlier arrivals. On big stations with many designated connections this keeps more
   labels; `make bench` checks that queries stay under 300 ms.
9. **Platform-code collisions.** Within one station, a realtime platform code that matches more
   than one platform of the same mode is not resolved: the planned platform is kept and shown as
   "not confirmed".
10. **Validated profiles are frozen.** `validateProfile` checks a profile once per object and
    then freezes it (and its escalator settings), so a later change cannot skip the checks.
    Changing a profile means making a new object, which is how the app already works.
