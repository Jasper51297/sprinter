# Transfer model

This is the contract between the station builder (`server/src/sprinter_data/osm`, which produces
`PathFeatures` in the station artefacts) and the routing engine
(`server/src/sprinter_engine/transfer/`, which turns them into seconds). It also defines the
conservative pass-1 model.

## Personal model (pass 2): t_needed

```
t_needed = alight + onPlatform + path + gates + doorLead + reserve + calibration
         = alight + max(0, α × (onPlatform + path) + β) + gates + doorLead + reserve
```

| Term | Value |
|---|---|
| `alight` | `profile.alightS` |
| `onPlatform` | `artefact.on_platform_default_m / profile.flatPaceMps`. This is the "best door" assumption (the train's position on the platform is not modelled): it covers door → access point on A plus access point → door on B. With no artefact for the station: 20 m. |
| `path` | the minimum over the candidate paths P of `pathTime(P)` (below) |
| `gates` | `GATE_S` (10 s) when the transfer is between rail and metro: check-out plus check-in at the ticket gates (decision M7). 0 otherwise. |
| `doorLead` | A profile option (decision M11): `door_close_lead_s` from ModeConfig for the **onward** trip's mode (NS: 20 s) when `profile.respectDoorCloseLead` is on; 0 when it is off, **the default**. With it off, a transfer whose slack is shorter than that lead (you would board after the whistle) always gets the risk driver `boards-after-whistle`; its probability is kept. The conservative model (pass 1) and every fallback do not depend on this option. When it is on, no profile value or calibration can reduce it. |
| `reserve` | `profile.personalReserveS` |
| `calibration` | `wait + max(0, α × (onPlatform + path) + β(pair, bucket at the start of the walk)) − (onPlatform + path)`. Zero without calibration. It rescales only the movement and never makes it negative, so it can never eat into `alight`, `gates`, `doorLead` or `reserve`. `wait` is explained below; it is 0 unless the pair's calibration depends on the time of day. |

**Calibration that depends on the time of day (first-catchable-train rule).** β is kept per time
bucket (weekday 06:30–09:00 and 16:00–18:30 are peak; the rest of the weekday is off-peak;
weekends are one bucket). If β were simply read at the arrival time, arriving a little earlier
(in the peak, slow walk) could make you ready *later* than arriving a little later (off-peak,
quick walk). The search relies on "arrive earlier, never ready later": it only tries the first
train of a line you can catch. So the model computes the moment you are ready as

```
ready(arrival) = fixed terms + min over start ≥ arrival of (start + walk(start))
```

The walk time is constant between bucket marks, so only "start now" and the coming marks need
checking, and only while a mark is earlier than the best ready time so far. Pairs with no
time-dependent entry skip this entirely. When waiting is quicker, the wait is part of the
`calibration` term (so the breakdown still adds up), and the estimate carries the assumption
"includes N s waiting until HH:MM: your logged walk here is quicker from then (counted in the
correction)". `requiredPaceMps` subtracts the wait from the budget before converting to a pace.

**Calibration comes from one place.** The transfer models read the calibration state (the risk
model reads it to count logged outcomes per platform pair); the search has no time-bucket logic
of its own: `create_engine` takes no calibration.

**Saying so (CLAUDE.md rule 8).** A personal estimate that calibration changed (α ≠ 1, or an
entry for the pair) carries `learned`: the speed factor, the pair's correction (0 without an
entry) and the age-weighted outcome counts behind each. Its assumptions include "includes a
correction learned from your logged outcomes: speed ×0.93 (from 24 outcomes); this platform pair
at this time of day +12 s (from 6 outcomes)"; the pair's part only when it has an entry. Counts
below 10 have one decimal. The conservative estimate is never calibrated and has no `learned`.

**Input checks.** The engine refuses (with `TransferInputError`, never a plan) a profile with a
non-positive or non-finite speed, a negative or non-finite time, or a confidence floor outside
0–1; a mode config without an enabled mode or with a negative time; and calibration with α ≤ 0,
a non-finite β or a negative count. Profiles are frozen dataclasses, so a profile that passed
the checks cannot be changed afterwards; a changed profile is a new object and is checked again.

```
pathTime(P) = P.horizontal_m / flatPaceMps
            + P.stairs_up_rise_m / stairUpMps + P.stairs_down_rise_m / stairDownMps
            + Σ escalators: ESCALATOR_ENTRY_S + length_m / (ESCALATOR_BELT_MPS + escalatorSpeed)
            + P.lifts × LIFT_COST_S
```

- `escalatorSpeed` is `profile.escalator.addedSpeedMps`, and 0 when the mode is `stand`.
- Paths with lifts are only used when no path without lifts exists (the profile field
  `liftPolicy`, whose only value is `only-if-no-alternative`; decision M4). Such a transfer gets
  the `lift-required` risk driver and unknown risk.

| Constant | Value | Note |
|---|---|---|
| `ESCALATOR_BELT_MPS` | 0.5 | typical NL escalator |
| `ESCALATOR_ENTRY_S` | 3 | stepping on/off, short queue |
| `LIFT_COST_S` | 90 | wait + travel; deliberately pessimistic |
| `HEURISTIC_ON_PLATFORM_M` | 20 | when no artefact |
| `GATE_S` | 10 | rail ↔ metro check-out + check-in (M7) |

**Uncertainty (`sigmaS`).** By geometry: `osm` 10 s, `osm+manual` 8 s, `heuristic` 30 s. It
shrinks with the logged outcomes `n` for the pair in the time bucket of the calibration entry
used: `σ / sqrt(1 + n/5)`. The `sigmaS` of a calibration entry is not used.

**Feasible:** the engine emits a transfer only if the time needed under a model that allows it
(in pass 2 the personal or the conservative model, in pass 1 the conservative one) is
`≤ available`.
- `available = departure(onward at B) − arrival(inbound at A)`, using realtime times and
  platforms when an overlay is present.
- Staying on the same trip is not a transfer.
- Boarding is possible only where `pickup = 0`, alighting only where `drop_off = 0` (GTFS types
  1, 2 and 3 all count as impossible).

## How calibration is fitted (`server/src/sprinter_data/calibration/`)

The API server fits the calibration state from the outcome log (`docs/engine.md`, "How the API
hosts the engine"). The fit is a pure function: `fit_calibration(records, now, interpreter,
learn_from=...)` takes the stored `OutcomeRecord`s, the current time, a `TransferInterpreter`
over the timetable in service and the setting's "learn only from outcomes logged after", and
returns a `CalibrationFit` whose `state` is the engine's `CalibrationState`.

**What an outcome observes** (`observe.py`). The fit compares what happened with the
uncalibrated personal model:

- **M**, the model's movement, is `on_platform + horizontal + vertical` from the predicted
  breakdown. The breakdown keeps these terms uncalibrated and puts the whole correction (any wait
  included) in `calibration`, so leaving that term out gives the uncalibrated model.
- **P**, the physical fixed part, is `alight + gates`. The door-close lead and the reserve are
  margins on top of the time you physically need; an outcome says whether you caught the train,
  so they are not observed, and calibration cannot learn them away.
- **A**, the available time, is the live `available_s` when the outcome was logged in live mode,
  and the search's `available_s` otherwise. Live data more than 60 s old (STALE, decision M9)
  still gives A, but counts as no live data below.
- **W = T − P** is the movement you actually needed, T the time from arrival to the doors of the
  onward train.

Each outcome bounds W:

| Outcome | Observation | Spread σ |
|---|---|---|
| any, with seconds noted (s) | W = A − P − s (made), A − P + s (missed); the outcome gives the sign | √(15² + 10² [+ 30²]) s |
| room, no seconds | W < A − P − 10 s | √(15² [+ 30²]) s |
| just, no seconds | A − P − 10 s ≤ W ≤ A − P | √(15² [+ 30²]) s |
| missed, no seconds | W > A − P | √(15² [+ 30²]) s |

15 s is the day-to-day spread of your own time on one pair (door position, crowds), 10 s the
spread of the seconds you estimate, and the bracketed 30 s is added without live data at most
60 s old
(minute-rounded published times, small delays). Without such live data a miss, with or without
seconds, only says W > A − P, and only with probability 0.5: otherwise it is taken to be
explained by a late inbound train, which says nothing about your pace. Such a miss can therefore
never push a correction far.

**Which pair and which time.** An outcome counts for its logged platform pair, except when live
data changed the onward platform: the walk went to the platform live data named, so the outcome
counts for that pair, with M taken from the transfer model for it (the default parameters of the
logged profile) and P from the breakdown. When the current timetable does not know that platform
the outcome is left out (`platform-unknown`). A prediction that was the official change time (a
breakdown holding only `reserve`) takes M and P from the transfer model too; without a model path
it is left out (`no-model`). The time bucket is taken when the walk started: the record's
`inbound_arrival`, or `at` for records without it. The weight is 0.5^(age / 365 days)
(decision M15), the age counted from the same moment.

**Model and estimate** (`fit.py`). W = α_p × M + β_k + ε with α_p = 1 + a_p for the logged
profile p and β_k for the pair and bucket k. Priors (decision M13), each worth 10 of the most
precise observations (σ_ref = √(15² + 10²) s):

- β_k ~ N(0, σ_ref² / 10): n precise outcomes on a pair give n / (n + 10) of what they show, so a
  correction is halfway after 10;
- a shared a_0 ~ N(0, σ_ref² / (10 M̄²)) and a_p ~ N(a_0, σ_ref² / (10 M̄_p²)), M̄² the weighted
  mean of M² over all outcomes or the profile's. A profile without outcomes of its own gets
  1 + a_0.

α and the β's are told apart by how a deviation scales with the walk's length across pairs: with
outcomes on one pair only, the priors decide how much of it is pace and how much the pair.

The estimate maximises the weighted, penalised likelihood of the observations with EM: the E-step
replaces each observation by the expected W given its bound and the current parameters (for a
miss without fresh live data, mixed with the chance that it says nothing); the M-step is one pass
of exact coordinate updates (every β, every a_p, then a_0), each clipped to its bounds. It stops
when no parameter moves more than 10⁻⁷ in an iteration (at most 5,000 iterations). Records are
processed in (`at`, id) order, so the result does not depend on the order they are stored in.

**Bounds.** α_p and 1 + a_0 stay within 0.7–1.4 and β within −30 s (decision M14) to +180 s. The
upper bound is a data-quality guard: a pair that seems to need three more minutes points at a
wrong path or platform, not at your pace. The engine keeps the fixed terms whole whatever the
calibration.

**What the engine gets.** `PersonalCalibration(alpha=α_p, n)` for every profile, with n the
age-weighted count of all outcomes used (every outcome informs every profile's factor through
a_0); `PairCalibrationEntry(beta_s=β_k, sigma_s, n)` per pair and bucket with outcomes, n their
age-weighted count and `sigma_s` the prior-and-data spread of β_k (the engine does not use it).
Without any outcome used the state is `None`.

**History** (`history.py`). Per platform pair (attributed as above; an outcome the fit could not
interpret under its logged pair): the number of outcomes, room / just / missed, and the median of
W − M over the outcomes with seconds noted: your time on your feet minus the model's (margins
excluded); negative means you were faster. Every outcome counts, whatever the setting.

The tests (`server/tests/test_calibration_fit.py`) generate outcomes from known α and β and check
recovery as outcomes and pairs grow, the halfway point after 10 outcomes, the bounds, the decay,
the direction of each censored outcome, the weaker miss without live data, the attribution after
a platform change, and that the fit does not depend on the order of the records.

## PathFeatures semantics (what the station builder must produce)

- **Scope:** a path runs from an *access point* on platform A to an access point on platform B.
  It excludes the walk along the platform between the train door and the access point; that
  is `onPlatform`.
- **`horizontal_m`:** walking distance along footways, corridors, platforms and bridges.
  **Excludes** stairs, escalators and lifts, whose time comes from rise or length instead.
- **`stairs_up_rise_m` / `stairs_down_rise_m`:** summed vertical rise of the stairs used, per
  direction.
- **`escalators`:** in travel order. `direction` is the direction you travel. A path may only use
  an escalator in its running direction; when the direction is unknown, assume both.
- **`lifts`:** the number of lift rides.
- **`safety_flags`:** the union of the segments' flags (crowded, narrow platform, level
  crossing). Only legal pedestrian ways are routed; a pedestrian level crossing is legal, but
  always flagged.
- **`segments`:** ordered, for the transfer-detail view.
- **Candidate paths:** up to 4 per ordered platform pair. Take the fastest path under each of
  the four default profiles and deduplicate. Profiles weigh stairs, escalators and distance
  differently, so the best path can differ.

## Heuristic fallback (engine; no artefact, or the pair is missing from it)

| Situation | horizontal_m | stairs | Note |
|---|---|---|---|
| Same platform stop, or codes with the same base number (`5`, `5a`, `5b`) | max(10, straight-line distance between the platform coordinates) | none | same physical platform |
| Different platforms, both rail | max(150, 1.5 × straight-line) | 6 m down + 6 m up | tunnel or bridge assumed |
| Rail ↔ metro (or metro ↔ metro, different platform) | max(200, 1.5 × straight-line) | 8 m down + 8 m up | metro usually deeper |

`geometry = 'heuristic'`, σ = 30 s. The assumptions list includes "estimated geometry: no
station map for this platform pair".

## Conservative model (pass 1, NS-style)

This is the time NS-style rules require between arrival and departure. It is used for the
baseline pass and for every fallback.

1. **Change rules** from the snapshot for this platform pair, most specific first: trip + trip,
   then trip + any / any + trip, then generic.
   - type 3 → **not allowed** (`estimate` returns null)
   - type 0 or 1 *with a trip* → allowed whenever `available ≥ 0` (an NS-designated connection)
   - type 2 → `min_transfer_time`
   - a rule that carries no time (type 0 or 1 naming no trip, type 2 without a minimum) is
     skipped; of several rules at one level, any type 3 forbids the change, otherwise the
     largest time wins.
2. Otherwise, **rail → rail**: the complex's `standard_change_s` (IFF) when known, else
   ModeConfig `rail.conservative_change_s` (180 s). The snapshot builder writes
   `standard_change_s = -1` (unknown) for every complex, so the ModeConfig time applies.
3. **metro → metro**: ModeConfig `metro.conservative_change_s`. Across modes: `cross_mode_change_s`.

The NS change time already includes boarding, so no separate door lead is added. The returned
`TransferEstimate` puts the whole value in `breakdown.reserve`, with the assumption "official
NS-style change time" (or the rule that applied).
