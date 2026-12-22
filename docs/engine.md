# The routing engine

The routing engine, `server/src/sprinter_engine` (Python, numpy, numba), plans every journey.
The API server runs it for `POST /api/search` and `POST /api/reestimate`; `make verify` and
`make bench` run it too. The app does not plan: it asks the API. "How the API hosts the engine"
below describes the API server's use of it.

This document describes what the engine does, in plain prose, for reading alongside
`docs/transfer-model.md`, `docs/risk-model.md` and `docs/decisions.md`. A module name such as
`search/raptor` means `server/src/sprinter_engine/search/raptor.py`.

## What goes in and what comes out

The engine is a pure function library: it never reads files, the network or the clock (decision
D1, CLAUDE.md rule 6). Everything arrives as arguments:

| Input | Where it comes from |
|---|---|
| Timetable snapshot | Arrow files from the snapshot builder (`docs/snapshot-format.md`) |
| Station artefacts (optional) | `data/stations/*.json`, one per station complex |
| Delay model (optional) | `data/models/delay-model.json` (rail) |
| Line delay model (optional) | `<data>/models/line-delay-model.arrow` (metro, tram, bus; per server, decision R5), read as `LineDelayColumns` and indexed once as a `LineDelayIndex` that every risk model on the snapshot shares |
| Calibration (optional) | A `CalibrationState`: α per profile, β per platform pair and time bucket. The API fits it from your outcome log (`docs/transfer-model.md`, "How calibration is fitted"); `make verify` and `make bench` create the engine without it. |
| Realtime overlay (optional) | Per search. The API passes the overlay the worker wrote (`overlay.arrow`, read as `OverlayColumns`) when it belongs to the snapshot and is at most 10 minutes old. The engine also takes it as a `RealtimeOverlay` (objects, for tests and tools). |
| Query | From, to, either "depart after" or "arrive by" (a deadline), window (the departures considered: e.g. one hour after "depart after", or three hours before the deadline), `earlier_s` (depart after: also the departures up to this many seconds before it, but not before the clock; decision M17), mobility profile, max transfers, `modes` (the modes whose trips the search may board, sorted, each once; None: every mode; decision D34) |
| Clock (optional) | Per search, `now`: the caller's time. No departure before it is searched in an arrive-by query, nor before `depart_after` − `earlier_s` in a depart-after query. Realtime data is as old as its distance to `SearchResult.asked_at`: `depart_after`, or `now` when that is later, in a depart-after query; the window's start in an arrive-by query |

You get back two lists: the **baseline** (what an official planner would show) and the
**aggressive** options (only the ones the official planner would *not* show). Every aggressive
option is a bet: chance of making it, time saved if you do, and where you end up if you don't.
Every explanation in the result (risk drivers, the assumptions of a transfer estimate) carries a
stable code and its parameters next to the English sentence; see "Codes of the explanations".

Without station artefacts every platform pair uses the heuristic geometry; without a delay model
every change after a train is `unknown`, and without a line delay model every change after a
metro, tram or bus. None of these is an error.

Building it:

```python
from sprinter_data.verify.load import load_delay_model, load_snapshot, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import create_engine

snapshot = load_snapshot(path)                       # read_snapshot + snapshot_from_tables
models = create_transfer_models(snapshot, stations, calibration)   # stations, calibration optional
risk = create_risk_model(snapshot, delay_model, calibration, line_delays)  # all optional
engine = create_engine(snapshot, models, risk)
result = engine.search(query, overlay, now)          # overlay and now optional
```

Calibration reaches the engine only through the transfer and risk models: `create_engine` takes
none. It accepts only the transfer models made by `create_transfer_models`, because the compiled
search reads their tables (`NeededTables`), not their methods.

Engines of one snapshot may share their timetables: `create_engine(snapshot, models, risk,
timetables)` takes a `TimetableSource`, for example one `Timetables(snapshot)` passed to every
engine of that snapshot (the API's calibrated engines share the engine in service's). The source
must belong to the very same snapshot object; an engine whose source gives a timetable of
another snapshot raises `ValueError` on every search. `Timetables` builds the planned timetable
and the latest overlay's on first use (the overlay's sharing the planned one's unchanged arrays)
and is not synchronised: callers that share one between threads serialise `timetable()`
(`cached()` only reads).

## The timetable as the search sees it (`search/timetable`, `realtime/overlay`)

The snapshot is a table of *stop events*: one row per stop of one trip on one date, with UTC
times. The search needs two more views of it.

- **Effective times and platforms.** A copy of the event times, platforms and boarding/alighting
  flags. Without realtime it equals the plan. With a realtime overlay:
  - a cancelled trip can be neither boarded nor left;
  - a skipped stop likewise;
  - delays propagate the GTFS-realtime way: a stop without its own update inherits the last known
    delay of an earlier stop; stops before the first update keep their planned times. No stop
    departs before it arrives or arrives before the previous one departed;
  - an `actual_platform_code` moves that stop to the platform with that code *in the same
    station*: the planned platform when its own code matches, else the only platform of the same
    mode with that code. An unknown or ambiguous code keeps the planned platform, marked
    "not confirmed";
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

Everything is stored in flat numpy arrays (`TTArrays`, read by the compiled search).

### Memory layout

- **The snapshot in memory.** The trips are columns (`TripTable`): numpy arrays for the route,
  first event and event count, and `StringColumn`s for the ids, train numbers, headsigns and
  products (`columns.py`: each distinct string once, as UTF-8 bytes in one array, and a code
  per row). `snapshot.trips[i]` builds a `Trip` from row `i`; `snapshot.trips.id_index` finds a
  trip's row by its id by binary search in the id column (a snapshot's trips are sorted by id; a
  table built otherwise, as in the tests, is put in order once), and every engine of the
  snapshot uses that one index. The stop events (`StopEvents`) hold their times as float64, the
  type the compiled search reads, and every column is a read-only array.
- **One copy of each array.** The planned timetable's times, platforms and boarding flags are
  the snapshot's own arrays. A timetable with an overlay copies only what the overlay changes:
  the times when a trip is updated (not when every updated trip is cancelled), the boarding
  flags when a trip is cancelled or a stop skipped, the platforms (and the rule flags read on
  them) when a stop moves. Everything that depends only on the snapshot (per trip its mode, per
  platform its complex, the trip-specific rules as arrays: `TimetableBase`) is computed once per
  snapshot. Every array a timetable hands to the search is read-only, so every timetable has the
  same array types and the search is compiled once.
- **Compiled builds.** Applying an overlay (`realtime/overlay._apply`), grouping trips into
  patterns and splitting groups whose trips overtake (`search/timetable`), the rule flags and the
  ride graph of arrive-by searches (`search/bounds`) are compiled loops over the arrays; they
  release the GIL, so searches in other threads go on while a realtime timetable is built in the
  background. Plain-Python versions of them are kept in the tests
  (`tests/engine/timetable_reference.py`) and give the same arrays on random networks and
  overlays (`test_overlay_reference.py`).

## Transfer times (`transfer/`)

`docs/transfer-model.md` is the specification; the code follows it term by term.

- **Personal model (pass 2):** alight + walking on the platforms ("best door") + the fastest path
  for your profile + ticket gates (10 s between two different modes of train, metro, tram and
  bus, decisions M7, M16 and M19; none for bus ↔ bus) + the operator's door-close lead of the
  *onward* trip (only if your profile respects the whistle; see below) + your reserve. The gates
  and the door lead follow the trips' modes: a bus at a stop the snapshot calls a tram stop
  (GTFS-NL stops served by tram and bus) is a bus. Paths come from the station artefact; a pair
  missing from it (or no artefact) uses the heuristic table, which reads the stops' own modes
  and walks between two tram or bus stops at street level (decisions M16 and M19). The compiled
  search reads the gates from a table of every pair of modes built with the models' own
  function (`gates_s`), indexed by the trips' modes. A search never knows where the trains
  stand; an opened itinerary can (below, "Refining an opened itinerary").
  - **Calibration** only rescales the movement (platform walk + path):
    max(0, α × movement + β). It can make the walk shorter or longer but never negative, so it
    can never eat into getting off, the gates, the door lead or your reserve.
  - **Time of day.** β can differ per time bucket (peak, off-peak, weekend). The model then uses
    the moment you would be ready if you started walking now *or* at a coming bucket mark,
    whichever is sooner: "ready = min over start ≥ arrival of (start + walk(start))". So arriving
    earlier never makes you ready later, which the search relies on (it only tries the first
    train of a line you can catch). A wait shows up in the calibration term, with an assumption
    saying how long and until when.
  - **Input checks.** A profile with a zero, negative or non-finite speed, a negative or
    non-finite time, or a confidence floor outside 0–1; a mode configuration without an enabled
    mode or with a negative time; and calibration with α ≤ 0, a non-finite β or a negative count
    are refused with an error
    (`TransferInputError`), never turned into a plan. A transfer time that is not a number is
    never accepted by the search.
- **The whistle is a profile option (decision M11).** `respectDoorCloseLead`
  (`respect_door_close_lead` in the engine) is off in all four default profiles; a profile
  without the field counts as off.
  - Off: your personal plans do not count the 20 s door-close lead. A transfer with less slack
    than that lead only works by boarding after the whistle, and always carries the risk driver
    `boards-after-whistle` ("boarding N s into the last 20 s before departure…"). Its chance is
    kept, and it stays in the list in departure order (decision M17).
  - On: the lead is counted, and nothing reduces it.
  - Either way, pass 1 (the official-style baseline) and every fallback respect the whistle:
    they use the conservative model, which does not depend on this option. Their *risk* does not
    depend on it either: for baseline legs the engine makes the `official-only` check and
    computes the required pace with your profile as if the switch were on.
  - The driver appears only on transfers that your personal estimate made possible (tight
    transfers in aggressive options). A change that meets NS's time is not a "board after the
    whistle" change, whatever its slack against your own estimate.
- **Conservative model (pass 1 and all fallbacks):** the official change rules for that platform
  pair, most specific first (trip + trip, then trip + any or any + trip, then the pair). Type 3
  means "not allowed". Type 0 or 1 naming a trip means "allowed as long as the onward train has
  not left". Type 2 gives a minimum. A rule that carries no time (type 0 or 1 naming no trip,
  type 2 without a minimum) is skipped. Of several rules at one level, any type 3 forbids the
  change; otherwise the largest time wins. Without a rule: the NS standard change time of a
  rail → rail change at the station, or else the ModeConfig defaults (rail and bus 180 s, metro
  and tram 120 s, between modes 300 s), but never less than the default relaxed profile needs
  for that platform pair, door-close lead included, without calibration (decision M18). The compiled
  search adds the same floor from a table of that profile's movement time per platform pair
  (`NeededTables.floor_movement`), with the same terms in the same order.

In both fixture timetables every official change rule names both trips: `tt2027_20261214` has
type 0 (designated connection) and type 3 (forbidden) rules, `tt2026_20261211` also type 1
rules. The snapshot builder takes each station's NS standard change time from
`data/official/ns-change-times.csv` (decision D28): 2, 4 or 5 minutes at every Dutch rail
station. A rail change without a rule at a station the file does not list (stations abroad) takes
the 180 s ModeConfig default.

## The search: McRAPTOR over platforms (`search/raptor`)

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
  ridden in a pattern. When boarding after a change, the search also tries later trains of the
  pattern that have a favourable rule further along, as long as they can still beat the
  destination's best, and it passes over a train whose rule could hurt it further along. At the
  origin, inside the window, a later train has a run of its own (see "One run per departure"
  below); trains of one pattern that leave the origin at the same moment share a run, and that
  run boards each of them. The single run after the window boards at the origin as after a
  change.

  This protection is needed only briefly. An arrival at least the largest official change time
  earlier (the largest of the ModeConfig change times, the NS station times, the type 2
  minimums, and the default change time with the M18 floor of each platform pair a
  trip-specific rule of types 0–2 names) can make every change a designated connection allows,
  with at least as much slack. The bound depends on the data: 300 s on both fixture snapshots,
  more where such a rule names a pair whose relaxed walk is longer. So a privileged arrival is only
  kept next to arrivals less than that much earlier. The engine assumes this bound only for the conservative model of
  `create_transfer_models`, and only when no rule forbids changes without naming the inbound
  train; otherwise the protection has no time limit.
- **Mode.** Default change times and the ticket gates depend on the mode you arrive by, so
  labels of different modes are not compared.
- **Time of day.** Nothing to do in the search: the transfer model itself guarantees that an
  earlier arrival is never ready later (see Time of day above).
- **The window.** A journey leaving after the query window never makes one leaving inside it
  disappear (see below).

**Transfers are decided when boarding.** Labels sit on the platform where you got off. When the
search considers boarding a train at platform *q*, it looks at the labels on *every* platform of
that station (including *q* itself) and asks the transfer model how long the change takes:

- needed ≤ departure − arrival, or the train cannot be boarded from that label;
- the search boards only where `pickup = 0` and gets off only where `drop_off = 0` (GTFS types 1,
  2 and 3 all count as "not possible");
- staying on the same trip is never a transfer;
- transfers happen only between platforms of one station complex.

With the band criterion, the search also keeps a *later* train on the same line if it gives a
more comfortable change: "the 08:05 with 15 s spare, or the 08:20 with 3 minutes spare".

**One run per departure (range query).** For a one-hour window, the search runs once for every
distinct departure time from the origin in that window, starting with the latest. Labels are kept
between runs (this is called rRAPTOR). A journey that leaves later and arrives no later makes an
earlier one pointless, so the earlier runs only add what is genuinely new.

These runs board trains at the origin only inside the window. One more, separate run from just
after the window finds the best journeys leaving later. It is a single run that stands for every
later departure, so at the origin it boards as after a change: besides the first train of each
pattern it can catch, also later trains that an official rule further along can make better.
In pass 1 its journeys give, for each number of trains, the earliest official arrival leaving
after the window; they are used as references for "time saved" (they are real journeys).
Journeys leaving after the window are never shown, and they never hide a journey leaving inside
the window: SPR 1 leaving at 08:50 and arriving 10:00 is shown even though IC 2, leaving at 09:10
(outside an 08:00–09:00 window), arrives at the same time.

**Modes chosen (decision D34).** A query's `modes` lists the modes whose trips may be boarded
(None: every mode). The trips of one pattern share their mode (`TTArrays.trip_mode_idx`, whose
values `Timetable.mode_names` names), so the search never queues a pattern of a mode left out
(`SearchSpec.modes_left_out`), and a departure of such a trip gives no run of its own at the
origin. Both passes, the run after the window, the fallbacks and the diagnosis searches of
`explain_transfer` keep to the query's modes; with every mode chosen a search is exactly the
search without a choice. A change to or from a trip of a mode left out cannot happen, since that
trip is never boarded.

**Destination pruning.** Once something has reached the destination at 08:42, any label that
arrives somewhere at 08:42 or later, with no fewer trains and no better band, cannot lead
anywhere better and is dropped.

**Time range: more days in the snapshot cost a search nothing.** A snapshot holds one or more
service dates (the worker builds 5 by default, `SPRINTER_SNAPSHOT_DAYS`; the fixture snapshots
hold 2), but a search only looks at the trains of its own time range:
- **Start:** a run never boards a train that leaves before the run starts. Per run, the search
  binary-searches each pattern for its first trip that still leaves at or after that moment
  somewhere. A train of the previous service date that runs past midnight is just a trip with
  its real (epoch) times, so it is included exactly when it still runs.
- **End (the journey horizon):** no train is boarded that leaves more than **24 hours after
  the end of the query's window** (`JOURNEY_HORIZON_S`). For a fallback the 24 hours count from
  the arrival where the connection was missed. A pattern with no trip inside the range is not
  scanned, and a platform's patterns are not even looked at past the first one that starts
  after the horizon.

Within the horizon a search finds the same journeys whatever the number of days in the snapshot,
including overnight ones (the last train tonight, the first one tomorrow morning). A query whose
only way on leaves more than 24 hours after the window gets no journey.

## Two passes and the diff (`engine`, decisions D8 and D9)

1. **Pass 1 (baseline)** uses the conservative model and ignores the slack band, like an official
   planner: any change the rules allow is fine. Its journeys that leave inside the window are
   the `baseline` list. Ignoring the band keeps "same, but one train later for comfort" out of
   that list.
2. **Pass 2 (personal)** allows a change when *either* your personal model *or* the official
   rules allow it, and uses the slack band as a criterion. With "either", pass 2 is never worse
   than pass 1; the property tests check that on random networks. Your profile can be slower than
   the official time: the relaxed profile needs about 205 s for a heuristic rail-to-rail change
   (225 s when it respects the whistle), where the conservative model allows 120 s at a station
   whose NS standard change time is 2 minutes, or 180 s at a station without one (abroad).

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
4. **Time saved** is measured against the earliest arrival among pass-1 journeys that leave no
   earlier than this option. If there is none, the saving and the bet are `null`.
5. **Fallbacks (D9).** For every tight (or official-only) transfer of an aggressive option the
   engine asks: if I miss it, standing on the platform where I got off at my arrival time, what
   is the best *conservative* way on? The missed train and the train I got off are excluded,
   and so is every trip of a mode the query leaves out (decision D34). The fallback is cached
   per transfer.
6. **The bet** (formula in `docs/risk-model.md`) covers all tight and official-only transfers in
   order:
   - the expected arrival is "miss the first, take its fallback" + "make the first, miss the
     second" + … + "make them all";
   - `expectedSavingS` = baseline arrival − expected arrival, unknown if any probability or
     fallback is unknown;
   - `freeBet` means every fallback arrives no later than the baseline.

   It is computed as differences from the baseline arrival, because epoch seconds are large
   numbers and subtracting two large sums would lose precision.
7. **Order (M17).** By departure, then arrival, then fewer transfers, whatever the risk. A
   profile's confidence floor hides options whose known chance is below it; options with
   unknown risk are never hidden by it.

Every transfer in every itinerary carries:
- the time **needed** and its breakdown. For baseline transfers that is the official time. For
  aggressive itineraries it is the smaller of the personal and the official time among those
  that fit the available time (the personal one for tight transfers);
- the official time (`conservativeNeededS`), **slack**, risk, and the **pace you would need** to
  use up exactly the available time;
- `personalNeeded`: your own personal estimate (with your whistle setting), or `null` when your
  model has no path. The app's live mode uses it, so the countdown follows your own pace even on
  a baseline change.

## Arrive by (`engine`, decision D24)

A query names either `depart_after` or `arrive_by`; a `Query` with both or neither raises
`ValueError`. In an arrive-by query `window_s` is how many seconds of departures are considered
(the API's default is three hours, `DEFAULT_ARRIVE_BY_WINDOW_S` in
`sprinter_contracts/search.py`).

1. **The window.** No journey from the origin to the destination takes less than the shortest
   ride between them (`search/bounds`): a shortest path over the complexes, each edge the
   shortest ride between two consecutive stops of any trip of one mode in the timetable searched
   (planned, or with realtime times), changes and dwell times left out. The path uses only the
   edges of the query's modes (decision D34), so it is never shorter than over every mode and
   still never longer than a journey on those modes: leaving out a fast mode (a bus of 10 minutes)
   moves the window back to where a slower journey on the other modes (a train of 90 minutes) can
   still leave, where a bound over every mode would have searched too late. Nothing leaving after
   `deadline − shortest ride` can arrive in time, so the window ends there and holds the
   `window_s` seconds before it; a journey longer than the window is found. When the caller
   passes `now`, the window starts no earlier than `now`: a train that has left is neither an
   option nor the reference of a bet. The edges (one per pair of complexes and mode) are
   computed once per timetable (about 25 ms on the fixture snapshot, 65–110 ms on five days),
   under one lock so that two searches never build the same graph, and kept with it; the
   shortest path takes under 1 ms. `SearchResult.window`
   gives the window searched. When nothing is found, `arrive_by_empty` says why:
   - `past`: nothing leaving at `now` or later arrives by the deadline (no train you can still
     take arrives by then). Either the window would end before `now` (the window is null), or
     `now` cut the window's start and what is left of it holds no journey in time;
   - `unreachable`: no rides of the query's modes connect the two stations (the window is
     null);
   - null: a window that `now` did not cut holds no journey in time.
2. **The search.** Both passes run the range search above over the origin's departures in the
   window. No train leaving after the deadline is boarded (the search's `board_until` is the
   deadline itself), and there is no run after the window: nothing leaving after the window can
   arrive by the deadline, and the reference of every bet (step 4) leaves inside the window.
   Journeys arriving after the deadline are dropped.
3. **The baseline.** Of the pass-1 journeys arriving by the deadline, a journey is kept unless
   another leaves no earlier with no more transfers; of journeys equal on both, the one arriving
   first (`deadline_front` in `search/journey`). So for each number of transfers the baseline
   holds the latest departure that arrives in time, when no journey with fewer transfers leaves
   as late. The latest of them is the **latest official option**.
4. **The bets.** The same front of the pass-2 journeys arriving in time, with the slack band as a
   third criterion (a journey leaving a little earlier with more slack is kept, as depart-after's
   pass-2 front keeps "the 08:05 with 15 s spare, or the 08:20 with 3 minutes spare"), gives the
   candidates. A candidate is an aggressive option when it has a tight transfer and leaves
   *later* than the latest official option (decision M12 mirrored: a bet that does not let you
   leave later is not shown). An official journey that beat it would leave later than the latest
   official option, so no pass-1 check is needed. Without an official option in time every
   candidate with a tight transfer is shown.
5. **Saving and bet.** `savingS` and the bet's `savingIfMadeS` are the departure minus the latest
   official option's departure: how much later you can leave. Fallbacks are the same as for a
   depart-after query. The bet adds `lateIfMissedS`: the latest fallback arrival minus the
   deadline (0 or less: still in time; null when a fallback is missing). `freeBet` means every
   fallback arrives by the deadline; `costIfMissedVsBaselineS` compares the latest fallback with
   the official option's arrival. The expected saving is the later departure minus the expected
   lateness past the deadline (`docs/risk-model.md`), and the order is as for depart-after
   (M17).
   Without an official option in time there is no saving: `savingS`, `savingIfMadeS`,
   `expectedSavingS` and the cost are null, and the bet still gives the chance, `lateIfMissedS`
   and `freeBet`.
6. **Free bets are rare.** Missing the one tight change of a bet and taking its fallback is
   itself an official journey that leaves as late as the bet. When that journey arrives in time,
   it is an official option leaving as late, so the bet is not shown. A free bet appears only
   when that journey is not an official option within the query's limits: it needs more
   transfers than the query allows, or the bet has more than one tight change.
7. **Realtime age.** The engine reads no clock. A depart-after query measures the age of
   realtime data against `depart_after`, or against `now` when the caller passes a later one;
   the earlier departures `earlier_s` adds do not change it. An arrive-by query measures it
   against the window's start, which is no earlier than `now` when the caller passes it (the
   API does). The result gives that moment as `asked_at`; coach advice builds an itinerary again
   with it.

`explain_transfer` takes depart-after queries only (`ValueError` otherwise), and `now` like
`search`. It explains against the search's own window, the earlier departures included.

## Risk (`risk/`)

`docs/risk-model.md` is the specification. In short:

- Risk is **unknown** (`pMake = null`) in these cases:
  - the selected walk crosses train tracks at a level crossing (its `safety_flags` hold
    `level_crossing`): the barriers may close for the train being run to (driver
    `level-crossing`, decision M21; first among the risk model's drivers, after only
    `official-only`, `estimate-short` and `boards-after-whistle`, which the search adds).
    Crossing tram tracks (`tram_tracks`) is only a warning;
  - the inbound ride is a metro, tram or bus whose line has no entry with at least 30 samples
    in the line delay model (or no line model is loaded): line + arrival stop + time bucket,
    line + stop, line + bucket and line are tried, of the ride's own line and mode only
    (driver `no-delay-history.metro`, `.tram` or `.bus`; decision R5). The line is the first
    two parts of the trip's `realtime_trip_id` (`GVB:6:35032` → `GVB:6`), the stop the arrival
    platform's GTFS stop id;
  - the inbound ride is a train and no rail delay model is loaded (`no-delay-history.no-model`,
    also for a metro, tram or bus when neither model is loaded), or a ride of another mode
    (`.other-mode`). This holds in live mode too;
  - the onward ride is a bus boarded at a stop that is not a timing point (GTFS `timepoint` 0):
    its time there is an estimate and it may leave early (driver `bus-time-approximate`,
    decision D32). The engine passes the boarding stop event's `timepoint` to the risk model
    (`RiskInput.onward_timepoint`);
  - the geometry is heuristic and that platform pair has fewer than one logged outcome, counted
    with their age weights over all time buckets (rule R3);
  - the only path needs a lift (decision M4);
  - the rail delay model has no usable entry for a train, not even a global one.
- Otherwise the chance is P(inbound delay + model error ≤ slack):
  - a train's delay comes from the rail model's most specific histogram with at least 30
    samples (the global histogram is used with any number of samples), read as **whole
    minutes**, as the Rijden de Treinen archive records them: a 60 s bin is a point mass at its
    lower edge ("on time" = 0), a wider bin an even spread over the whole minutes it contains.
    The chance is an exact sum over those minutes (no integration);
  - a metro, tram or bus line's delay comes from its entry (above), in **seconds**: each bin's
    share is spread evenly over the bin, and the chance is integrated exactly per bin
    (`risk/line.py`). Its driver is `inbound-delay.line-history`;
  - the model error is normal, with variance σ² + 300 s² (the ±30 s rounding of minute times,
    the one place where rounding enters).
- **Live mode:** only when the realtime update covers the inbound arrival at this stop (a delay
  given there or earlier on the trip) and is at most 60 s old (decision M9). The age is measured
  against the query's "depart after" time, because the engine has no clock; in an arrive-by query
  against the start of its departure window, which is no earlier than the caller's `now`. The available time
  already uses realtime times, so the delay is inside the slack, and the chance is
  Φ(slack / √(σ² + 30²)). Older data falls back to history and is flagged `realtime-stale`; a
  platform code that could not be resolved keeps `platform-not-confirmed`. Live risk also needs
  a usable history entry (rail or line): without one, risk is unknown.
- Bands: ≥ 0.9 high, ≥ 0.7 medium, else low.
- Drivers are listed most important first: `official-only` or `boards-after-whistle` when they
  apply; then, for unknown risk, the reasons it is unknown, or else inbound delay and model
  uncertainty (the one with the larger variance first); then platform-change likelihood,
  unconfirmed platform, stale realtime, and the official rule (not allowed / onward may wait).

## Codes of the explanations (decision D27)

Every risk driver, every assumption of a transfer estimate and the detail of a `no-path` or
`outside-window` diagnosis carries a stable `code` and its `params` next to the English sentence
(a driver's `detail`, an assumption's `text`, a diagnosis's `detail`), so the app can show the
explanation in its own language and falls back to the sentence. A driver's code is its `kind`, or
`kind.variant` where the kind has several sentences (`no-delay-history.metro`). The parameters
hold what the sentence shows: the same rounded numbers, epochs (UTC seconds; the sentence shows
local time), station and trip ids, train numbers and names.

`sprinter_contracts/texts.py` lists every code with its parameters and their types;
`docs/risk-model.md` lists the drivers' codes, `docs/transfer-model.md` the assumptions'. A
test (`server/tests/test_texts.py`) reads every code from the engine's source and requires the
list to hold exactly those, and checks the explanations of many searches against it.

## Why wasn't my connection found? (`explain_transfer`)

`make verify` asks the engine to explain each golden case (depart-after queries only). The
possible answers:

| Diagnosis | Meaning |
|---|---|
| `found` | The transfer is in the baseline or aggressive results. |
| `trip-not-in-snapshot` | A train id is not in this timetable. |
| `no-path` | Unknown station; a train does not call there; a train does not let passengers off or on there; it is cancelled (realtime); it is of a mode the query leaves out (decision D34); or no legal walking path exists. |
| `infeasible` | Needed > available, with the full time breakdown of your personal model (of the conservative model when yours has no path). |
| `outside-window` | The inbound train cannot be reached from the origin leaving inside the window, or the destination cannot be reached after the onward train. |
| `max-transfers` | A journey through this transfer needs more transfers than allowed (says how many). |
| `dominated-by` | A journey through it exists within the limits, but another option is at least as good (leaves no earlier, arrives no later, no more transfers). The better itinerary is returned. |
| `saves-no-time` | The journey through it is a bet, but an official journey leaving no earlier arrives no later, so the bet is not shown (decision M12). That official itinerary is returned. |
| `below-confidence-floor` | The pass-2 journey that matches or beats the best journey through it is a bet whose chance of making all its transfers is below the profile's confidence floor, so it is not shown. That bet's itinerary (it need not use the transfer itself), its chance (`pMake`) and the floor are returned. |

The detail of `no-path` and `outside-window` has a code (see "Codes of the explanations"):
`no-path.unknown-station`, `no-path.cancelled`, `no-path.mode-not-chosen` (a train of a mode the
query leaves out), `no-path.does-not-call`, `no-path.no-alighting`,
`no-path.no-boarding`, `no-path.no-walking-path`, `outside-window.inbound-unreachable`,
`outside-window.destination-unreachable` and `outside-window.not-returned`.

The engine first checks that both trains and all three stations exist, then whether the transfer
is in the results, then the other diagnoses from top to bottom. The last five come from two extra
searches with the same pass-2 rules:
- **from the origin to "on the inbound train when it reaches the station"**, which gives the
  fewest trains needed and the latest departure. The inbound train is always tried there, even
  when an earlier train of the same line is catchable, and no other train's arrival can hide it.
  Otherwise the earlier train would be reported as "cannot be reached" instead of
  `dominated-by`;
- **from "just got off the inbound train" onwards**, boarding only the expected onward train
  first.

## Further behaviour

- **Calibration time bucket** = the risk model's bucket (weekday-peak / weekday-offpeak /
  weekend). β is taken at the moment you start walking (arrival, or a later bucket mark if that
  makes you ready sooner); σ shrinks with the logged outcomes of the pair in that bucket. A
  pair's own `sigmaS` in the calibration is not used. The 10 s ticket gates (M7) are not
  calibrated, so a negative β can shrink the walk but never the gates.
- **Fallbacks without a known inbound train.** `fallback_from` searches the best conservative
  continuation from a platform and time, excluding the given trips, with up to four transfers.
  Rules that name an inbound trip do not apply; rules for any inbound trip and the mode defaults
  do. The relaxed profile is used only to pick the walking path shown.
- **Staying seated.** The snapshot has no block ids, so a train that continues under another
  trip id is treated as a transfer.
- **Validated profiles.** Profiles are frozen dataclasses, so one that passed the checks cannot
  change afterwards; validated profiles are remembered by value.

## How correctness is checked

- **Unit and regression tests**, built with the network DSL (`testing/dsl`), in
  `server/tests/engine/`. They cover every diagnosis, every change-rule type, overnight trips and
  trips across service dates, cancellations, delays, skipped stops and platform changes, live
  risk, the bet formula and the whistle option (`test_whistle.py`). `test_search_invariants.py`
  and `test_lines_and_profiles.py` hold the properties the search keeps around calibration,
  official rules, realtime, the window and lines of several trains. `test_buses.py` covers
  changes involving a bus: the gates by the trips' modes (also at a stop served by tram and bus,
  in the Python models and the search), the street heuristic, the official-style times and an
  onward bus at a stop that is not a timing point (the DSL's `trip(..., approximate=...)` names
  the stations where a trip's times are an estimate). `test_modes.py` covers a query's modes
  (decision D34): a mode left out is never boarded (the options, the bets, their fallbacks, the
  departures from the origin), every mode chosen gives exactly the result without a choice, the
  arrive-by window over the chosen modes' rides (`unreachable` when none connect the stations),
  and `fallback_from`, `refine` and `explain_transfer` with modes.
- **A brute-force reference** (`testing/reference`) answers the same question by plain recursion
  over stop events:
  - "from every departure in the window, what is the earliest arrival with 1, 2, … trains,
    changing only where the official rules allow?";
  - no RAPTOR, no labels, no patterns.

  Property tests (hypothesis, `test_properties.py`) build 1,000 random networks per run, with
  trips anchored to each other's arrivals (so tight connections are common). They include
  trip-specific official rules, realtime overlays (delays, skipped stops, cancellations, platform
  changes), calibration, trips after midnight and on the next service date, both whistle
  settings, trips of every mode (buses also at tram stops) and, in a third of them, a choice of
  modes (the reference then boards only trips of those modes, and no journey of either pass
  rides another). The tests check that:
  - pass 1 finds **exactly** the reference's best journeys (departure, arrival, trains);
  - pass 2 finds every best journey of a second reference that changes wherever your personal
    model *or* the official rules allow (the exhaustive pass-2 reference);
  - pass 2 is never worse than pass 1 (earliest arrival, and every in-window pass-1 journey is
    matched or beaten);
  - every emitted transfer has needed ≤ available, and a personal estimate never needs less than
    getting off + gates + door lead (when respected) + reserve, whatever the calibration. A second
    test (300 networks) draws its calibration only from what the fit can produce: α 0.7–1.4 and
    β −30 to +180 s;
  - rides and transfers alternate, times move forward, and boarding and alighting are allowed
    where they happen;
  - the fast path of each transfer model equals its full estimate (300 networks);
  - arrive by (1,000 networks, the deadline mostly at the arrival of a journey only pass 2
    finds, the caller's clock in a third of them, a delay model and one logged outcome per
    platform pair so that rail chances are known; `check_arrive_by` in
    `tests/engine/helpers.py`): nothing leaving after the window (or, without a window, from
    `now` on) arrives in time; the baseline is exactly the reference's latest departure arriving
    in time per number of rides; every bet arrives in
    time, leaves later than the latest official option, and has its saving, chance, lateness if
    missed, free-bet flag, cost and expected saving as defined; and every best pass-2 departure
    in time that leaves later than the official option is matched by a bet leaving no earlier
    with no more rides (profiles without a confidence floor).

  `test_lines.py` does the same on 1,500 networks built from **lines** (several trains of one line
  a few minutes apart, so "the first catchable train" matters), with calibration whose β differs
  between peak and off-peak around 09:00, and asks each also as an arrive-by query. A second property there (1,500 runs) builds two trains
  of one line around that peak boundary.
- **More days, same work** (`test_days.py`): one network replicated on 1 to 5 service dates.
  - A Monday query gives identical results with 1, 2, 3 or 5 days.
  - Its work counters (`diagnostics`: runs, rounds, labels and `boardings`, the trips the
    search tried to board) are identical with 2, 3 or 5 days. Tuesday lies inside the horizon,
    so a Monday-only snapshot can need less.
  - A query on the last day of 5 gives the same results and work as a snapshot of that day
    alone.
  - Just after midnight, the previous service date's last train is used.
  - The horizon edge: a train 24 h after the window is boarded, a later one is not.
- **Coverage gates** (`make test-py`, part of `make test`; see "Tests, coverage and speed").
- **`make verify`** runs the golden and negative cases on the frozen fixture timetables
  (`docs/verification.md`).
- **Arrive by** (`test_arrive_by.py`): the baseline and the bets on small networks, the bet
  formula, the "leaves later" rule and band variants, and the edges: no train in time, a journey
  arriving exactly at the deadline, the window's first second, a journey longer than the window,
  departures before `now`, `past` and `unreachable`, a deadline after midnight with trips over
  24:00 and of the next service date, both DST days (the window counts elapsed seconds),
  origin = destination, and the age of realtime data. A property (300 networks) checks that the
  shortest ride never exceeds any journey of the exhaustive reference, and with modes left out
  never any journey on the modes chosen, nor falls below the bound over every mode.
- **Benchmark.** `make bench` times ten one-hour, four-transfer queries (Monday 14 December 2026
  08:00, Running profile) and five arrive-by queries (arrive by 10:00 that day, three-hour window,
  four transfers) and two long arrive-by journeys (Maastricht → Groningen and Vlissingen →
  Delfzijl, arrive by 18:00, Sprint profile, five transfers) on the fixture snapshot
  `tt2027_20261214` with `data/stations` and the delay model, five runs each. Then, on the
  tram fixture `tt2027_20261214_tram` (rail, metro and tram; its snapshot is built when missing
  or out of date), the same ten queries and five tram queries: Utrecht Centraal → Nieuwegein
  City and Den Haag Centraal → Kurhaus (tram only), Amsterdam Centraal → Museumplein (tram with
  a change), Amsterdam Centraal → IJsselstein Binnenstad (train, then tram from Utrecht CS
  Jaarbeursplein) and Rotterdam Centraal → Kurhaus (train, then tram in Den Haag). It prints the
  times and enforces no limit.

## Refining an opened itinerary (decision D30)

When an itinerary is opened, the API places each change's trains on their platforms
(`transfer/vehicle.py`, `docs/transfer-model.md` "Trains on the platform") and asks the engine to
build the itinerary again with those positions. The search itself never passes positions, so its
results, caches and benchmark do not depend on them.

- `rides_of` finds an itinerary's rides in the snapshot from each ride's trip, planned boarding
  and alighting platforms, departure and arrival (`RideCall`): the trip's stop at the boarding
  platform whose planned departure lies nearest the ride's departure, and its later stop at the
  alighting platform whose planned arrival lies nearest the ride's arrival, each at most
  `MAX_RIDE_SHIFT_S` (6 h) away and only where the timetable lets passengers board and alight.
  `change_stops` gives each change's station, stops and platforms (realtime platforms with an
  overlay). Both raise `ValueError` for rides that do not belong to the snapshot or do not meet.
- `unusable_rides` says, per ride, whether the timetable with an overlay cancels its trip or
  skips (or closes to passengers) its boarding or alighting stop, as the search reads the
  overlay.
- `refine` builds an itinerary for those rides with the search's own leg builder
  (`_transfer_leg`, the same code `_builder` uses), on the timetable with the given overlay and
  realtime data as old as at the given moment (the search's window start), with one
  `TransferVehicles` per change. It builds a bet (`stage` aggressive: needed, slack, risk, bet)
  or an official itinerary (`stage` baseline: the official time with your estimate, the pace
  you would need and the official-only check from it). A bet's change keeps the fallback it
  had: missing it still leads there. A change that needs a fallback and has none (it became
  tight or official-only) gets the conservative continuation the search's fallback code finds
  (`_fallback`, decision D9, with up to `DEFAULT_MAX_TRIPS` rides, boarding only the `modes`
  given: the search's, decision D34). The bet uses the search's
  formulas (`bet_of`, and the deadline bet with the latest official journey's departure and
  arrival; the probability and lateness sums are one shared helper). `refine` raises
  `ValueError` when the rides do not meet or one of them cannot be taken (`unusable_rides`).
- **A change that does not fit.** When neither your estimate nor the official time fits in the
  time available, the refined change keeps your estimate with its negative slack, a risk from
  the same risk model, the driver `estimate-short` (how many seconds your estimate is short)
  and slack band 4. A search never builds such a change.
- **Boarding after the whistle** (decision M11, CLAUDE.md rule 7). On a tight change of a bet,
  the driver `boards-after-whistle` appears whenever the change needs boarding after the
  whistle: with a profile that ignores the whistle when the slack is shorter than the door-close
  lead, with one that respects it (its estimate holds the lead) when the slack is negative. Its
  seconds into the lead are capped at the lead. In a search only the first case can occur.
- **Slack bands.** A change's band is 0 (2 minutes or more), 1 (1–2 min), 2 (30–60 s), 3 (under
  30 s) or 4 (below 0 s: it does not fit, which live mode calls NO-GO); `worst_slack_band` is
  the worst of an itinerary's changes. Only a refined itinerary can have band 4.

## The code (`server/src/sprinter_engine`)

### Where the code lives

| Module | Responsibility |
|---|---|
| `types.py` | Frozen slotted dataclasses for the snapshot, profiles, estimates, risk, queries, results |
| `profiles.py`, `time_ams.py` | Default profiles; Europe/Amsterdam local time, time buckets, bucket marks |
| `lru.py` | The bounded per-profile caches |
| `jsmath.py` | Rounding (halves towards +infinity) and number-to-text formatting (the shortest decimal that reads back as the same number, no trailing `.0`) for every number in a text |
| `transfer/` | Path catalog, heuristic geometry, rules, calibration, validation, the personal and conservative models, trains on the platform (`vehicle.py`) |
| `risk/` | Normal distribution, delay histograms, the risk model |
| `realtime/overlay.py` | Delays, cancellations, skipped stops and platform changes on the stop events; the overlay as columns (`OverlayColumns`) |
| `columns.py` | Strings in numpy arrays (`StringColumn`) and lookups in a column sorted by its values (`SortedIndex`) |
| `search/timetable.py` | Patterns, rule flags and time ranges as numpy arrays (`TTArrays`) |
| `search/needed.py` | The transfer models as arrays for the search (`NeedArrays`) |
| `search/raptor.py` | The compiled McRAPTOR search |
| `search/journey.py` | Journeys from destination labels, Pareto filtering |
| `engine.py` | Two passes, the diff, bets, fallbacks, ranking, `explain_transfer`, `fallback_from`, refining an opened itinerary |
| `snapshot.py` | `TimetableSnapshot` from the tables `sprinter_data.snapshot.arrow_io.read_snapshot` returns; rejects unknown modes and trips that are not consecutive runs of stop events in trip order (the timetable index requires that layout) |
| `serialize.py` | Results as camelCase JSON; profiles read back from it |
| `testing/` | The network DSL and the exhaustive reference search used by the tests |

### Purity

`sprinter_engine` does no I/O and reads no clock or randomness (CLAUDE.md rule 6). The callers
(`sprinter_api`, `sprinter_data`) load the files.

- Ruff's banned-api list applies to `src/sprinter_engine/**` only: `time`,
  `datetime.datetime.now`/`utcnow`/`today`, `datetime.date.today`, `random`, `secrets`,
  `numpy.random`; `os`, `pathlib`, `io`, `shutil`, `subprocess`, `socket`, `urllib`, `httpx`,
  `glob`, `fileinput`, `mmap`, `pickle`, `tempfile`, `logging`, `sys.stdin`/`stdout`/`stderr`;
  and numpy's file functions (`load`, `save`, `savez`, `savez_compressed`, `fromfile`, `memmap`,
  `loadtxt`, `savetxt`, `genfromtxt`, `fromregex`, `numpy.lib.npyio`, `numpy.lib.format`).
- A test (`tests/engine/test_basics.py`) parses the source and rejects calls to `open`, `input`,
  `print`, `exec`, `eval`, `__import__` and `breakpoint`, the methods `tofile` and `dump`, and
  `datetime64`/`timedelta64` with `"now"` or `"today"`.

### The compiled search

`search/raptor.py` holds the whole search in one numba function (`_kernel`) with every array
bound to a local variable once; the sections inside it are: a run from a seed, a round, scanning
a pattern, boarding, the change time of the pass's transfer model, adding a route entry,
alighting, creating a label and marking a station. The visiting order of labels, route entries
and patterns decides ties, so changing it changes which of two equally good journeys a search
returns.

- Search state lives in preallocated arrays, new for every search. When one fills up, the
  search stops with an overflow code and runs again with four times the room; the search is
  deterministic, so the answer is the same.
- The compiled functions of the search release the GIL (`nogil`). They read the timetable's and
  the transfer models' arrays and write only the search's own state, so searches in different
  threads run at the same time, and Python work in other threads (loading a snapshot, building
  a realtime timetable) goes on while they run.
- Movement times per platform pair (`PathCatalog.movement`, `transfer/paths.py`) are computed
  once per profile value (profiles are frozen dataclasses, so equal profiles share the cache) for
  every pair within a complex, with array operations over the candidate paths' numbers
  (`PairTable`: per pair its walk along the platforms and its candidates; per candidate its
  flat metres, stair rises, lifts and escalator lengths; built once per catalog). They equal,
  number for number, what `select` gives pair by pair (`test_transfer.py`,
  `test_station_artefacts.py`). The catalog creates a pair's `PairGeometry` and `SelectedPath`
  objects only for the pairs that Python code asks for (estimates of found journeys,
  explanations). The movement tables, the path choices, the calibration tables and the validated
  profiles keep the 32 most recently used profiles (`sprinter_engine/lru.py`).
- The path catalog and the official rules do not depend on calibration:
  `create_transfer_models(..., share=models)` builds models that use those of other models of
  the same snapshot and station artefacts. The API builds every calibrated engine that way, so
  all engines of one snapshot share one catalog and its movement tables.
- numba compiles the kernel in each process on first use and keeps nothing on disk, so the first
  search of a process also builds the timetable index and compiles. `make bench` prints its
  time separately; on the development machine it was about 4 s.

### How the API hosts the engine (`server/src/sprinter_api/engine_host.py`)

The API process holds one uncalibrated engine in service, built with the public API above from
the current snapshot (the directory named by `runtime/snapshots/current.json` in the data
directory), the station maps (`SPRINTER_STATIONS_DIR`), the delay model
(`models/delay-model.json`) and the line delay model (`models/line-delay-model.arrow`, read with
`read_line_model` before the snapshot; a missing or refused file, or one that cannot be
indexed, means none, and the log names the kind of failure), and, per signed-in account, what
it learned from that account's outcome log (decision D19). Every engine on one snapshot,
calibrated or not, shares the one `LineDelayIndex`.

- **Requests.** `POST /api/search` takes a `SearchRequest` (`sprinter_contracts/search.py`):
  `departAfter` or `arriveBy` (exactly one), two different stations, an optional window
  (one hour after `departAfter`, three hours before `arriveBy` when absent) and optional
  `modes` (decision D34: at least one, each once, at most one entry per mode, all of them modes
  of the timetable in service,
  `TimetableStatus.modes`; otherwise 422 `invalid-request` naming `body.modes`; absent: every
  mode). It answers a
  `SearchView`: the id of the snapshot the engine searched, which question was asked
  (`timeMode`) and the deadline, the query as planned, the engine's result as `to_json` writes
  it, a lookup that names every station, platform and trip index the result uses (a trip with
  its train number, product, line, headsign and mode), and whether
  realtime data and calibration were applied. The API passes its clock as `now`. A trip's line
  (`views.line_of`, decision D33) is its route's GTFS `route_short_name`; for a train only when
  that holds a digit ("IC37", "RB51"), since one without ("Sprinter", "Intercity") is a product
  name; null for an empty name.
- **Station options.** `GET /api/station-options` lists every station complex of the timetable
  in service where some trip lets passengers board or alight, sorted by name
  (`views.station_options`, built once per timetable): id, name, NS
  code, position to 5 decimals (none for the position 0, 0, which GTFS-NL gives the stations
  abroad), other names from `config/station-aliases.yaml` (by lower-case NS code, read with
  `sprinter_contracts.yamlio` and checked by the `StationAliases` contract; a file that cannot be
  read gives none and a warning in the log) and then the names of the stop areas merged into
  it, its `modes` (`views.complex_modes`: the modes of the trips that let passengers board at one
  of its platforms, at a stop before the trip's last, or alight, at a stop after its first,
  sorted, so a stop served by tram and bus, a tram platform in the snapshot, holds both when
  both stop there; a complex with none, served only on demand, is left out of the list),
  and `nearestExcluded` for a station without a position or named "Onbekend" (RET metro stop
  areas). `complex_modes` reads the stop events in slices of `EVENT_CHUNK` (2^20) to keep its
  temporary arrays small. The app works out the nearest stop and the nearest train station on
  the phone (decision D26). The list is gzipped once per timetable as well and sent that way to
  a client that accepts gzip (`Vary: Accept-Encoding`); it counts against the account's reads. `POST
  /api/reestimate` answers the personal model's `TransferEstimate` for one transfer to a newly
  assigned platform code (or `null`). The code names a rail platform of the change's complex
  (NS's live data names no other; a metro and a tram stop of one complex may share a code); it
  carries the `snapshotId` of the search its indices
  come from, and the API answers 409 when the engine in service has another. A request names a
  profile id; the API plans with the account's stored profile of that id (`GET`/`PUT
  /api/profiles`): the contract bounds every number (`MobilityProfile`), `profile_from_json`
  reads it and `validate_profile` checks it again (a refusal is a 422 with the engine's
  message). Any other exception from the engine is a contentless 500. With the two trips' train
  numbers and service date, the re-estimate places the trains with the compositions the server
  already holds for coach advice (never a new NS call).
- **Coach advice** (`sprinter_api/coach.py`, decision D30). `POST /api/coach` takes one
  itinerary of a search as the search returned it, the search's snapshot id, deadline,
  `askedAt` (the moment its realtime age was measured against) and modes (a fallback `refine`
  searches again boards only those; decision D34; checked as a search's are, 422 naming
  `body.modes` for a mode the timetable in service does not hold). The host finds its rides (`rides_of`, `change_stops`; 409 for another snapshot,
  422 for rides or changes that do not belong to it) on the timetable with the overlay a search
  would use now, asks NS Virtual Train for the trains of each change (only today's), places them
  on their platforms from the last change to the first, and answers a `CoachView`: the itinerary
  built again by `refine` (as a bet or as an official itinerary), and per change the coach to
  ride in, or why there is none (a metro, tram or bus side has no NS train number:
  `no-train-number`). When no position was used, or the overlay cancels a ride or
  skips one of its stops (those changes: `cancelled`), the itinerary is answered as it was
  sent. `docs/security.md` describes its NS budget and cache.
- **Reloads.** Every 30 s the API compares the snapshot pointer, the manifest's modification
  time and both delay models' modification times and sizes with those of the engine in service.
  On a change it builds a new engine in a background thread, runs one warm-up search on it and
  then puts it in service; searches meanwhile use the previous engine. Data that fails to load
  leaves the previous engine in service and is not tried again until it changes. A new engine
  drops every account's calibrated engine (it belongs to the previous timetable); each account
  plans with its last fit's state until it is fitted again.
- **Calibration per account** (`sprinter_api/calibration.py`). An account's *planner* is the
  engine in service plus the account's fit of its outcome log (`docs/transfer-model.md`, "How
  calibration is fitted"): all its stored outcomes, the server's clock, its setting, and the
  timetable's platforms (to read a live platform code, which names a rail platform). When learning is on and a state was
  fitted, the account plans with an engine whose transfer and risk models get that
  `CalibrationState`; otherwise with the engine in service, exactly as `make verify` builds it.
  - **Fits run in one background worker only**, one at a time for the whole server, and at most
    one queued per account; no request fits or waits in a threadpool thread.
  - **Stored fits.** Every fit is stored in the database (table `fits`): the snapshot id it was
    fitted on, its summary with the `CalibrationState`, the account's calibration view as JSON,
    and the account's `log_version` it read (a counter every write to the account's outcomes or
    setting moves on). It goes with its account. When the host holds nothing for an account
    (after a restart), the stored fit is read: if it is of this snapshot and of the log as it is
    now, the account plans with it and nothing is fitted again; otherwise it is planned with at
    once, as a provisional summary, while the worker fits the account again (the status says
    `updating` meanwhile). A stored state that the checks or the engine refuse plans without
    calibration and is fitted again.
  - **The calibration view** (`GET /api/calibration`) is served from the stored view (the last
    64 also in memory), with the setting stored now and `updating` added; it never asks for a
    fit, and it is refreshed by every fit of the account.
  - **First fits.** An account with neither (its first fit) has its fit queued as urgent: due
    30 s ago (`URGENT_LEAD_S`), so it goes ahead of the fits queued since but behind any that
    has waited longer, and no queued fit is passed over for ever. One request per account waits
    for it on the event loop, up to `fit_wait_s` (2 s), before it takes a search slot; further
    requests of that account go on without it at once (a search without calibration, saying so
    in `SearchView.calibration.used`; the view with 503 `calibration-pending`). `GET
    /api/status` never waits: it queues the fit and answers `updating`. Every fit, asked for or
    not, starts no sooner than `calibration_min_interval_s` (10 s) after the account's previous
    one.
  - **What is kept.** For every account, a small summary of its latest fit (the
    `CalibrationState` and the counts the status shows), up to 4,096, the least recently active
    account's dropped first, and the calibration views of the 64 accounts fitted or viewed most
    recently. A fit's observations and history are not kept. The fit reads the log page by page
    into compact records (`fit_records`): the fields it uses only, ids interned.
  - **Calibrated engines** are kept for the `calibrated_engines` (4, at least 1,
    `SPRINTER_CALIBRATED_ENGINES`) accounts that searched most recently. Only a search keeps
    one; the status and the calibration view never build an engine. Every calibrated engine
    searches the timetables of the engine in service (`SharedTimetables`, one per snapshot) and
    its trip index, and its transfer models share the path catalog and official rules of the
    engine in service (`share=`), so it holds only its calibrated models, risk model and
    per-engine tables, and is built in a few tens of milliseconds. A built timetable is handed
    out without a lock; builds are serialised, the planned one and the overlay ones under
    separate locks, and an overlay whose timetable could not be built is not tried again (its
    searches run on planned times).
  - **Refused states.** A state that is not finite, lies outside the bounds or fails
    `validate_calibration` is refused before the engine sees it; the worker also builds the
    engine once to learn whether the engine accepts the state. Either way the account plans
    without calibration (a warning is logged), and the view and the status say so (`refused`,
    `inUse`).
  - **After a change** to an account's outcomes or setting, its fit runs again once no further
    change has come for 2 s (`calibration_debounce_s`), and no sooner than 10 s after its
    previous fit began (`calibration_min_interval_s`). When the state differs and the account has
    an engine kept, the worker builds its new engine and runs the warm-up search on it before it
    replaces the old one; the account's searches meanwhile use what it had. The state is rounded
    (`docs/transfer-model.md`), so a fit of an unchanged log keeps the engine.
  - **Failures.** A fit that fails counts as handled: the account keeps what it plans with, an
    error is logged, and the fit is tried again after 60 s, doubling up to 30 minutes
    (`calibration_retry_s`, `calibration_retry_max_s`), until it works or the account's outcomes
    or setting change again. A fit that cannot read the outcome log is tried again the same way
    (an account with no fit yet plans without calibration meanwhile); the store also tells the
    host when the log can be read again (`OutcomeStore.on_recover`), and the waiting fits then
    run at once.
  - **Deleted accounts.** `forget` drops everything kept for an account and remembers its id, so
    a fit or a search that ends after the deletion keeps nothing for it.
  - **A new timetable.** When a new snapshot starts loading, the calibrated engines and the
    realtime timetable are dropped first, so they are not held next to the new engine; while it
    loads, searches use planned times and build calibrated engines without keeping them. Once it is in service, every summary becomes a
    provisional one on the new engine (its stored view is shown until it is fitted again), the accounts that had one are
    fitted again in the background, the most recently active first, and calibrated engines are
    built again by their accounts' next searches.
  - At shutdown the worker stops before the outcome store closes; a closed store never opens
    again. One account's outcomes never change another account's plans.
- **Warm-up.** The warm-up search (Running profile, one hour, at most 3 transfers, from 08:00
  on the first service day, for the first of Schiedam Centrum → Utrecht Centraal, Rotterdam
  Centraal → Amsterdam Centraal and Utrecht Centraal → Amsterdam Centraal the snapshot has;
  without any, from one trip's first stop to its last, a minute before it leaves) pays the
  numba compile of the first search in the process and builds the planned timetable. Until the
  first engine is in service, a search waits up to 20 s for it and then answers 503.
- **Concurrency.** Searches and re-estimates run in the threadpool, two at a time; a request
  that cannot start within 5 s answers 503. The compiled search releases the GIL, so two
  searches run in parallel (above, "The compiled search"). The per-profile caches (`lru.py`) are
  shared by the threads and take a lock.
- **Realtime.** Every 5 s (`overlay_check_every_s`), and once a new engine is in service, a
  background thread reads the overlay file when its modification time, size or inode changed
  (straight into `OverlayColumns`, `sprinter_data/realtime/overlay_file.py`) and builds its
  realtime timetable on the engine in service's `SharedTimetables`; only then is the overlay
  *published* there. Searches never read the file or build a realtime timetable: they pass the
  published overlay, so successive searches share one overlay object and its timetable, and
  until the first overlay is published on an engine they use planned times.
  - **Which realtime timetables are kept.** `SharedTimetables` holds the published overlay's
    timetable only (`current()` gives the overlay and its timetable together). A search keeps
    the pair it picked (`OverlayPick.timetable`) until it ends, and a refresh holds the
    timetable it builds until it publishes it; a newer publish lets the previous one go, and it
    is freed once the last search that picked it ends. Other realtime timetables are found only
    while something holds them (a weak map from overlay to timetable): asking for one that
    nothing holds raises `TimetableUnavailable` and builds nothing.
  - `sprinter_api/overlay.py` decides whether a search uses it: only when it belongs to the
    engine's snapshot and its `as_of` is at most 10 minutes from the server's clock; a file that
    cannot be read (any error of the reader), or whose timetable cannot be built, leaves the
    previous overlay in use, marked `notRefreshed`, and is not read again until it changes. A
    refresh that runs while a new snapshot loads builds nothing and marks nothing; the refresh
    that follows the load builds the newest overlay's timetable on the engine then in service
    when the overlay belongs to its snapshot. When a search with the overlay raises, the API
    runs it again on planned times.

### Tests, coverage and speed

- `server/tests/engine`: the unit and regression tests of the engine, and the hypothesis property
  tests described above.
- Coverage (`make test-py`, also in CI): coverage cannot see inside compiled code, so the example
  tests of the engine (all but `test_properties.py` and `test_lines.py`) run a second time with
  `NUMBA_DISABLE_JIT=1`, which runs the kernel as plain Python, and add to the same data. Branch
  coverage is on. The gates are 85 % for `server/src`, 90 % for `sprinter_engine` and 100 % for
  `sprinter_engine/transfer`.
- Parallel runs: `make test-py` runs both passes in parallel processes (pytest-xdist, `--dist
  worksteal`), one per CPU core by default. `PYTEST_WORKERS=N` sets the number of processes, and
  `PYTEST_WORKERS=0` runs every test in one process (for a debugger). Tests share no writable
  state: each writes in its own temporary directory, and a timetable built into a shared
  directory (`ensure_snapshot`) is built by one process at a time behind a file lock. On the
  development machine (11 cores) the two passes take about 2.5 minutes together.
- `make bench`, ten queries, median of five runs each, measured on the development
  machine:

  | Snapshot | Median | Slowest (Delft → Leeuwarden) |
  |---|---|---|
  | Fixture (2 days) | 68 ms | 100 ms |
  | 5 days (`SPRINTER_BENCH_SNAPSHOT=dir`) | 72 ms | 101 ms |

  The five arrive-by queries on the fixture: median 49 ms, slowest 56 ms (Amsterdam Centraal →
  Eindhoven Centraal), each searching three hours of departures that can still arrive in time;
  the two long ones (Maastricht → Groningen, Vlissingen → Delfzijl, Sprint profile, five
  transfers): 39 and 40 ms. On five days: median 50 ms, slowest 59 ms; long ones 40 and 37 ms.
  On the tram fixture (2 days, with trams), measured with other work running on the machine:
  the same ten queries median 117–120 ms, slowest about 235 ms (Den Haag Centraal → Groningen,
  82,426 labels against 23,657 without trams); the five tram queries median 41 ms, slowest
  125–131 ms (Amsterdam Centraal → IJsselstein Binnenstad).
