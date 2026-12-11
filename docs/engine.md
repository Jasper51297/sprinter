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
`createEngine(snapshot, transferModels, risk, calibration)` (`web/engine/src/index.ts`).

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
    station*. An unknown code keeps the planned platform, marked "not confirmed".
- **Patterns.** Trips that call at exactly the same platforms in the same order (and have the
  same mode) are grouped, then sorted by time. The search relies on one rule: within a pattern,
  no trip overtakes another. If two trips in a group do overtake (an IC passing a Sprinter on
  the same platforms), the group is split. Then "the first trip I can still catch" is also the
  first one to arrive anywhere further along.

Everything is stored in flat number arrays, because the same code must run fast on a phone.

## Transfer times (`transfer/`)

`docs/transfer-model.md` is the specification; the code follows it term by term.

- **Personal model (pass 2):** alight + walking on the platforms ("best door") + the fastest path
  for your profile + the operator's door-close lead of the *onward* train + your reserve +
  calibration. Paths come from the station artefact; a pair missing from it (or no artefact)
  uses the heuristic table.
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

A label is dropped if another label at the same platform, in the same or an earlier round, is at
least as good on arrival *and* band. That is how the search stays small.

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
journeys) but are never shown. Every journey that leaves inside the window has its own run, so
for those the comparison by departure time is exact.

**Destination pruning.** Once something has reached the destination at 08:42, any label that
arrives somewhere at 08:42 or later, with no fewer trains and no better band, cannot lead
anywhere better and is dropped.

## Two passes and the diff (`engine.ts`, decisions D8 and D9)

1. **Pass 1 (baseline)** uses the conservative model and ignores the slack band, like an official
   planner: any change the rules allow is fine. Its journeys that leave inside the window are
   the `baseline` list.
2. **Pass 2 (personal)** allows a change when *either* your personal model *or* the official
   rules allow it, and uses the slack band as a criterion.

   Why "either"? Your profile can be slower than the official time. The relaxed profile needs
   about 225 s for a heuristic rail-to-rail change, where NS allows 180 s. With the personal model
   alone, pass 2 could miss connections pass 1 finds. With "either", pass 2 is never worse than
   pass 1, and the test suite checks that on random networks.
3. **The diff.** A pass-2 journey becomes an **aggressive option** when:
   - it leaves inside the window;
   - at least one of its transfers is *tight*, meaning the official rules would not offer it
     (available < conservative time, or the rules forbid it);
   - no pass-1 journey beats it (leaves no earlier, arrives no later, no more transfers).
4. **Time saved** is measured against the earliest arrival among baseline journeys that leave no
   earlier than this option. If there is none, the saving and the bet are `null`.
5. **Fallbacks (D9).** For every tight transfer the engine asks: if I miss it, standing on the
   platform where I got off at my arrival time, what is the best *conservative* way on? The
   missed train and the train I got off are excluded. The fallback is cached per transfer.
6. **The bet** (formula in `docs/risk-model.md`) covers all tight transfers in order:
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
  use up exactly the available time.

## Risk (`risk/`)

`docs/risk-model.md` is the specification. In short:

- Risk is **unknown** (`pMake = null`) in these cases:
  - no delay model is loaded;
  - the inbound train is a metro;
  - the geometry is heuristic and nothing is logged for that platform pair;
  - the only path needs a lift (decision M4).
- Otherwise the chance is P(inbound delay + model error ≤ slack):
  - the delay comes from the most specific histogram with at least 30 samples;
  - the model error is normal, with variance σ² + 300 s² (the ±30 s rounding of minute times);
  - the integral uses 5-point Gauss–Legendre quadrature per histogram bin. Against the exact
    integral the largest error measured is 6 × 10⁻⁴, at a slack where the chance is close to 0.
- **Live mode:** with a realtime overlay the available time already uses realtime times, so the
  delay is inside the slack. The chance is then Φ(slack / √(σ² + 30²)).
- Bands: ≥ 0.9 high, ≥ 0.7 medium, else low.
- Drivers are listed most important first: inbound delay or model uncertainty (whichever has
  the larger variance), then platform-change likelihood, unconfirmed platform, stale realtime,
  and the official rule (not allowed / onward may wait).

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

The last three come from two extra searches with the same pass-2 rules:
- **from the origin to "on the inbound train when it reaches the station"**, which gives the
  fewest trains needed and the latest departure;
- **from "just got off the inbound train" onwards**, boarding only the expected onward train
  first.

## How correctness is checked

- **Unit tests** with the fixture DSL (`web/engine/src/testing/dsl.ts`) cover:
  - every diagnosis;
  - every change-rule type;
  - overnight trips and trips across service dates;
  - cancellations, delays and platform changes;
  - live risk and the bet formula.
- **Property tests** (`engine.property.test.ts`, fast-check) build 1000 random networks per run,
  with trips anchored to each other's arrivals so tight connections are common. They check that:
  - every emitted transfer has needed ≤ available;
  - baseline transfers satisfy the official rules, and tight ones the personal model;
  - rides and transfers alternate, times move forward, and boarding and alighting are allowed
    where they happen;
  - pass 2 is never worse than pass 1;
  - the fast path of each transfer model equals its full estimate.
- **Coverage:** 100% of `engine/src/transfer/**` (the gate), ≥ 90% of the engine overall.
- **`make verify`** runs the golden and negative cases on the frozen fixture timetables.
- **`make bench`** times ten typical one-hour, four-transfer queries on the fixture snapshot. The
  target is under 300 ms per query in Node (on the development machine: median ≈ 190 ms, max
  ≈ 290 ms).

## Choices that are the owner's to revisit

These are implementation decisions where the specification left room. Each is easy to change.

1. **Pass 2 = personal *or* official.** This keeps pass 2 never worse than pass 1. A change that
   only the official rules allow is shown with the official time as "needed".
2. **Pass 1 ignores the slack band**, so the baseline list does not fill up with "same, but one
   train later for comfort".
3. **Generic type 0/1 rules** (naming no trip) carry no time and are skipped. Several rules at
   one level: the most conservative wins.
4. **Live risk still needs a delay model** (step 1 of the risk model is applied literally).
   Realtime older than 180 s is flagged `realtime-stale`; its age is measured against the
   query's departure time, because the engine has no clock.
5. **Calibration time bucket** = the risk model's bucket (weekday-peak / weekday-offpeak /
   weekend) of the inbound arrival. σ shrinks with the logged outcomes *in that bucket*. A
   pair's own `sigmaS` from calibration is not used (the specification does not mention it).
6. **Fallbacks** exclude the missed onward train *and* the train you got off.
   `fallbackFrom(...)` (no inbound train known) uses the mode defaults, and the relaxed profile
   only to pick the walking path shown.
7. **A train that continues under another trip id** (stay seated) is treated as a transfer: the
   snapshot has no block ids yet.
8. **Quadrature:** the specified 5-point rule is used. An exact closed form exists
   (G(u) = uΦ(u) + φ(u)), should more precision ever matter.
