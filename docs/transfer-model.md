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
| `onPlatform` | The walk along the platforms at `profile.flatPaceMps`: door → where the path leaves platform A, plus where it reaches platform B → door. Without the trains' positions (every search) it is `artefact.on_platform_default_m`, the "best door" assumption; with no artefact for the station, 20 m. With them (an opened itinerary, decision D30) it is the walk from the trains' doors (below, "Trains on the platform"). |
| `path` | the minimum over the candidate paths P of `pathTime(P)` (below) |
| `gates` | `GATE_S` (10 s) when the inbound and onward modes differ and both belong to `GATED_MODES` (rail, metro, tram, bus): check-out plus check-in at the ticket gates, a card reader pole or the bus's card reader (rail ↔ metro: decision M7; tram ↔ rail or metro: decision M16; bus ↔ rail, metro or tram: decision M19). 0 within one mode (bus ↔ bus included), and for any change to or from another mode. The modes are the trips' (the vehicles'), not the platforms': a bus at a stop the snapshot calls a tram stop is a bus. The search reads the same values from a table built with `gates_s` (`NeededTables.gates`, by inbound and onward trip mode). |
| `doorLead` | A profile option (decision M11): `door_close_lead_s` from ModeConfig for the **onward** trip's mode (NS: 20 s; tram and bus: 10 s, not verified, decisions M16 and M19) when `profile.respectDoorCloseLead` is on; 0 when it is off, **the default**. With it off, a transfer whose slack is shorter than that lead (you would board after the whistle) always gets the risk driver `boards-after-whistle`; its probability is kept. The conservative model (pass 1) and every fallback do not depend on this option. When it is on, no profile value or calibration can reduce it. |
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
| `GATE_S` | 10 | check-out + check-in between two different `GATED_MODES` (M7, M16, M19) |
| `GATED_MODES` | rail, metro, tram, bus | modes whose changes with each other include `GATE_S` |
| `STREET_MODES` | tram, bus | modes whose stops are at street level |
| `HEURISTIC_STREET` | min 30 m, 1.5 × straight line, no stairs | between two stops of `STREET_MODES` without a station map (M16, M19); below, "Heuristic fallback" |
| `HEURISTIC_MAX_STRAIGHT_M` | 1000 | the most straight-line distance the heuristic counts between two platforms of one complex, m |
| `DOOR_FRACTIONS` | ¼, ¾ | a coach's doors, as fractions of its length from its front end (D30) |
| `STOP_BOARD_SIGMA_M` | 10 m | uncertainty of a stop-board position, per side (D30) |
| `STOP_BOARD_SPREAD_M` | 10 m | boards for the chosen count farther apart leave the position unknown |
| `ALIGN_TOLERANCE_M` | 5 m | an NS platform item agrees with an access point of its kind |
| `ALIGN_MIN_ITEMS` | 2 | items that must agree before NS's position is used |
| `TRUSTED_ALIGN_ITEMS` | 4 | items that must agree before NS's position gives a known risk |
| `STOP_BOARD_RISK_KNOWN` | False | whether a stop-board position gives a known risk |
| `MIN_AXIS_TRAVEL_M` | 50 m | the neighbouring stops must lie this far apart along the platform's axis |

**Uncertainty (`sigmaS`).** By geometry: `osm` 10 s, `osm+manual` 8 s, `heuristic` 30 s. It
shrinks with the logged outcomes `n` for the pair in the time bucket of the calibration entry
used: `σ / sqrt(1 + n/5)`. Then each side of a change whose train position comes from the stop
boards adds `STOP_BOARD_SIGMA_M` at the profile's flat pace, in quadrature, unshrunk (where a
train stops does not depend on the pair's outcomes): `sqrt((σ / sqrt(1 + n/5))² + k ×
(STOP_BOARD_SIGMA_M / flatPaceMps)²)` for `k` such sides. A position NS publishes adds nothing.
The `sigmaS` of a calibration entry is not used.

**Feasible:** the engine emits a transfer only if the time needed under a model that allows it
(in pass 2 the personal or the conservative model, in pass 1 the conservative one) is
`≤ available`.
- `available = departure(onward at B) − arrival(inbound at A)`, using realtime times and
  platforms when an overlay is present.
- Staying on the same trip is not a transfer.
- Boarding is possible only where `pickup = 0`, alighting only where `drop_off = 0` (GTFS types
  1, 2 and 3 all count as impossible).

## Trains on the platform (decision D30, `transfer/vehicle.py`)

A search assumes the best door. When an itinerary is opened, the API (`POST /api/coach`) places
the trains of each change on their platforms and estimates the change again with the same model;
`TransferContext.vehicles` carries the trains (`TrainAtPlatform`: every door's position along the
platform, with its coach and unit counted from the front). Positions are distances along a
platform's axis in the station map (`StationPlatform.axis_start` is 0, `axis_end` is
`length_m`), the axis `AccessPoint.position_m`, `StopBoard.position_m` and
`PathFeatures.from_position_m` / `to_position_m` use. Access points and path ends can lie
below 0 or above `length_m`: they are then on another area of the same island beyond the
platform's end (another section, or the head of a terminus), with no track in between.

**Direction of travel.** The trip's previous and next stops are projected on the platform's
axis (a local flat projection); the train travels from the previous toward the next. At its
first or last stop the one neighbour and the platform's middle decide. The direction is unknown
when the platform has no axis, when the stops lie less than `MIN_AXIS_TRAVEL_M` apart along it,
or when the train turns back here (previous and next stop on the same side).

**Where the front stops**, in this order:

1. *NS's published position.* NS Virtual Train draws the train (0 to its length) with the
   platform's stairs, escalators and lifts beside it (`perronVoorzieningen`) and says which end
   is the front (`rijrichting`: `RECHTS`, the right end). An item at `x` lies at
   `offset + s × x` along the platform, with `s` = +1 when the drawing's x grows in the
   direction of travel and −1 otherwise. Each pairing of an item with a map access point of the
   same kind (`TRAP` stairs, `ROLTRAP` escalator, `LIFT` lift) proposes an offset. For each
   offset, items and access points are matched one to one: pairs within `ALIGN_TOLERANCE_M`,
   closest first, each item and each access point used at most once. The offset with the most
   matched items (then the smallest total distance) wins, refined to the median of the offsets
   its matched items imply. At least `ALIGN_MIN_ITEMS` items must match, and the fit is refused
   as ambiguous when an offset more than `ALIGN_TOLERANCE_M` away matches as many items (stairs
   at equal spacing, for example). Items of an answer for another track than the train's
   platform are not used.
2. *The stop-board rule.* Among the platform's stop boards for the direction of travel, the
   front stops at the board for the smallest coach count of at least the train's coaches, or,
   when none is that large, at the largest. Boards for the chosen count that lie more than
   `STOP_BOARD_SPREAD_M` apart leave the position unknown; boards that agree give their mean.
3. Otherwise the train's position is unknown.

**Doors.** With NS's drawing direction, the units are laid out from the front with their own
lengths (drawn widths scaled to the train's length); each unit's coaches share its length
equally. Without it, every coach gets an equal share of the train's length, and a coach's unit
is known only for a train of one unit. Each coach has two doors, at `DOOR_FRACTIONS` of its
length. Only doors on the platform, between 0 and its `length_m` (the axis's length when the
map gives none), are used; a train with none there has an unknown position. A unit has at
least one coach and a positive length (the engine refuses others).

**The walk along the platforms.** For each candidate path, the inbound side runs from the
inbound train's door nearest `from_position_m` to it, and the onward side from `to_position_m`
to the onward train's nearest door. When the next change of the itinerary advises a coach of
the onward train, boarding counts the walk to a door of that coach's unit (matched by NS's unit
number); when the units cannot be told apart that way and the train has several, to a door of
that coach itself. A side whose train position or path position is unknown, or whose train has
no such door, counts half of `on_platform_default_m`. The
candidate with the least `onPlatform + path` time wins (this choice is not cached).
`requiredPaceMps` uses the same walk.

**Saying so.** An estimate that used the inbound train's position replaces `best-door` with
`coach` (the coach to ride in, counted from the front, its unit, and where the position comes
from); one that used the onward train's position adds `onward-door` (with the unit, or the
coach, the next change needs, when it needs one).

**Validated positions and risk.** A position places the train and sets the walk, σ and the coach
advice whatever its source. It gives the change a known risk only when it is validated: an NS
position with at least `TRUSTED_ALIGN_ITEMS` agreeing items. A stop-board position gives a known
risk only while `STOP_BOARD_RISK_KNOWN` is true, and it is false. A change whose estimate uses
a position that is not validated has unknown risk with the driver `position-unvalidated`
(`docs/risk-model.md`).

**Calibration and positions.** The pair correction β is fitted to the movements of logged
outcomes, which are your estimates as the app recorded them: best-door estimates from searches
and coach-aware estimates from opened itineraries alike. β is added to either kind of estimate
in the same way.

## How calibration is fitted (`server/src/sprinter_data/calibration/`)

The API server fits a calibration state from each account's outcome log (`docs/engine.md`, "How
the API hosts the engine"). The fit is a pure function: `fit_calibration(records, now, interpreter,
learn_from=...)` takes the stored `OutcomeRecord`s, the current time, a `TransferInterpreter`
(which platform of a station a live platform code means in the timetable in service) and the
setting's "learn only from outcomes logged after", and returns a `CalibrationFit` whose `state`
is the engine's `CalibrationState`.

**What an outcome observes** (`observe.py`). The fit compares what happened with your
uncalibrated personal model, with your profile as you had it set:

- **M**, the model's movement, and **P**, the physical fixed part (getting off + gates), come from
  the record's `predicted.personal`: your personal estimate, which the app records with every
  outcome, also when the prediction shown was the official change time. A record without it uses
  a personal predicted breakdown (`on_platform + horizontal + vertical` and `alight + gates`);
  the breakdown keeps these terms uncalibrated and puts the whole correction, any wait included,
  in `calibration`, so leaving that term out gives the uncalibrated model. A record without it
  whose prediction was the official change time (a breakdown holding only `reserve`) is left out
  (`no-profile-estimate`): the server does not know how you had your profile set, and estimating
  with the default values would bias the speed factor.
- The door-close lead and the reserve are margins on top of the time you physically need; an
  outcome says whether you caught the train, so they are not observed, and calibration cannot
  learn them away.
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
60 s old (minute-rounded published times, small delays).

**Impossible outcomes** are left out (`implausible`): an outcome that implies a walk below 0 s, or
more than 300 s beyond the longest walk calibration can produce for that transfer,
1.4 × M + 180 s (a point outside that range; room or just with an upper bound below 0; just or
missed with a lower bound above it). The upper bound lies at least 300 s beyond any walk the
calibration can learn, so leaving those outcomes out cannot bias a correction it can learn. The
contract already keeps every number of seconds in a record within one day.

**Outliers.** The noise is a mixture of two normals: with probability 0.95 the spread above,
with 0.05 a spread five times wider (a wrong platform, a train held at the doors, a misremembered
number). An outcome far from what the model and the other outcomes expect is taken to be of the
wide kind, whose pull is 1/25 of an ordinary one: one outcome cannot drag the fit, while many that
agree still move it. Without live data, a missed outcome (with or without seconds) only says
W > A − P, and only with probability 0.5: otherwise a late inbound train explains it, which says
nothing about your pace.

**Which pair and which time.** An outcome counts for its logged platform pair, except when live
data changed the onward platform: the walk went to the platform live data named, so the outcome
counts for that pair, with M from the record's `live.movement_s` (the movement of the server's
re-estimate for that platform, with your profile) and P as above. Without that movement it is
left out (`no-estimate-for-new-platform`); when the current timetable does not know the platform
too (`platform-unknown`). The time bucket is taken when the walk started: the record's
`inbound_arrival`, or `at` for records without it. The weight is 0.5^(age / 365 days)
(decision M15), the age counted from the same moment.

**Model and estimate** (`fit.py`). W = α_p × M + β_k + ε with α_p = 1 + a_p for the logged
profile p and β_k for the pair and time bucket k. Each prior is worth 10 of the most precise
observations (σ_ref = √(15² + 10²) s, decision M13):

- β_k ~ N(0, σ_ref² / 10): n precise outcomes on a pair give β n / (n + 10) of what they show, so
  half after 10. Outcomes without live data are noisier: with seconds noted, half after about 38.
- a shared a_0 ~ N(0, s × σ_ref² / (10 M̄²)) and per profile a_p ~ N(a_0, s × σ_ref² / (10 M̄²)),
  M̄² the age-weighted mean of M² over the outcomes used. A profile without outcomes of its own
  gets 1 + a_0.

The spread s says how far your outcomes can tell a speed factor apart from per-pair corrections.
It is computed over physical pairs (station, from-platform, to-platform; every time bucket of a
pair together), each with a weight that levels off, u_j = n_j / (n_j + 10), n_j its age-weighted
count:

    s = (1 − 1/K) × min(1, f / 0.1),    K = (Σ u_j)² / Σ u_j²,    f = Var_u(M_j) / E_u(M_j²)

K is the effective number of pairs, M_j a pair's age-weighted mean movement, and f how much the
walk lengths differ (walks spread evenly from 40 to 150 s give f ≈ 0.1). A speed factor scales
long walks more than short ones, so only pairs with different walk lengths can show one.

- With all outcomes on one pair (in any number of time buckets), or on pairs with the same walk
  length, s is practically 0: the speed factor stays at 1 and each pair's β carries its
  difference. The total correction at a single pair, (α − 1) × M + β, is then exactly what M13
  says: with precise outcomes 9 % of what they show after 1, 23 % after 3, 50 % after 10 and 75 %
  after 30.
- With outcomes on many pairs of different lengths that agree, the speed factor moves sooner than
  any one pair's β, because it learns from all of them: 20 pairs with walks from 40 to 140 s, one
  outcome each, all 20 % slower, give α ≈ 1.15.

For the speed factor, each physical pair also has a weight of its own (β's fit is unaffected):

- it counts with at most the evidence of the median pair, 1 / (τ² + 1 / Σc) as a random effect
  weighs it (τ² = σ_ref² / 10 is β's prior variance, Σc the pair's precision), and with at most
  the median pair's information about the factor, M² times that: one well-sampled pair, or one
  long walk, cannot set the factor alone;
- a pair whose offset (what the speed factor does not explain) lies far beyond τ is an unusual
  pair rather than evidence about your pace: its weight falls as a Student-t's with 4 degrees of
  freedom would, (4 + 1) / (4 + offset² / (τ² + 1 / Σc)).

So a pair 25 s faster than the model with 30 outcomes, beside five pairs of 40–160 s that show
the model is right, leaves the speed factor at 0.99 or more, whether those pairs have 1, 3 or 10
outcomes each.

The estimate has two stages, both computed with EM:

1. **Classes.** Each outcome gets the probability that the ordinary noise, the wide noise or (for
   a miss without live data) a late train produced it. First a fit in which each pair's own
   outcomes decide (β's prior is worth a tenth of an outcome, and β is not held to its bounds)
   finds each pair's level; it starts once from the model (β = 0) and once from each pair's
   median implied walk (a point: its value; just: the middle of its band; room: its upper bound;
   missed: its lower bound), and the start that reaches the higher penalised likelihood is kept.
   Then each outcome is judged against the level the *other* outcomes of its pair and time bucket
   show, with that same weak prior. Outcomes that agree with each other are ordinary, however far
   they are from the model or beyond the bounds; an outcome far from the rest of its pair is an
   outlier; and an outcome alone on its pair is judged against the model.
2. **Corrections.** The fit with the priors above, every outcome counted as its classes say, β
   held to its bounds.

So a large error that the outcomes agree on is learned as M13 says, up to the bounds, and a model
that is further off is never corrected less: at one pair with a 60 s walk and outcomes with
seconds noted, β after 10, 30, 100 and 300 outcomes is 63, 93, 111 and 116 s for a 120 s error,
108, 160, 180 and 180 s for 210 s, and 122 s after 10 and then 180 s for 240 s; errors of 360 s and
more reach 180 s after 10. Ten live misses where the model left 240 s give β ≈ 141 s (72 s where
it left 120 s). Room / just / missed without seconds carry less and are learned more slowly. One
outcome alone on its pair, far from the model (room with 11 s to spare where the model's walk is
100 s longer than the time available), is an outlier and leaves the speed factor at 0.99 or
more.

In each EM iteration the E-step turns every outcome into a target value and a precision: the
expected W under each noise (its value for a point, the mean of the normal truncated to its bound
otherwise), weighted by the probability of that noise and its precision; under a late train, the
current prediction. The probabilities are computed in log space, so they are never 0/0. The M-step
is one pass of exact coordinate updates (every β, every a_p, then a_0), each clipped to its bounds.
In the speed factor's update every outcome's precision is multiplied by its pair's weight. The
second stage stops when no parameter moves more than 10⁻⁷ in an iteration, the first stage at
10⁻⁴; either stops at once on a step that is not finite, and after at most 5,000 (first stage:
1,000) iterations. Records are processed in (`at`, id) order, so the result does not depend on the
order they are stored in.

**Bounds.** α_p and 1 + a_0 stay within 0.7–1.4 and β within −30 s (decision M14) to +180 s. The
upper bound is a data-quality guard: a pair that seems to need three more minutes points at a
wrong path or platform, not at your pace (evidence that far is mostly taken as outliers, so the
guard is rarely reached). The engine keeps the fixed terms whole whatever the calibration.

**What the engine gets.** `PersonalCalibration(alpha=α_p, n)` for every profile, with n the
age-weighted count of all outcomes used (every outcome informs every profile's factor through
a_0); `PairCalibrationEntry(beta_s=β_k, sigma_s, n)` per pair and bucket with outcomes, n their
age-weighted count and `sigma_s` the prior-and-data spread of β_k (the engine does not use it).
The numbers are rounded: α to 0.001, β and `sigma_s` to 0.1 s, counts to 0.01, so an unchanged log
gives the same state a while later. Without any outcome used the state is `None`. A result that
is not finite is refused (`rejected`), and the server also refuses a state outside the bounds or
one the engine's own checks refuse (`docs/engine.md`): the engine then plans without calibration.

**History** (`history.py`). Per platform pair (attributed as above; an outcome the fit left out
under its logged pair): the number of outcomes, room / just / missed, and the median of W − M over
the outcomes with seconds noted: your time on your feet minus the model's (margins excluded);
negative means you were faster. Every outcome counts, whatever the setting.

The tests (`server/tests/test_calibration_fit.py`) check recovery of α and β as outcomes and pairs
grow, from outcomes with seconds and from room / just / missed alone (generated from the
definitions of the outcomes); M13 at a single pair with nothing else logged and with other pairs
pinning the speed factor; that the speed factor moves sooner across pairs of different lengths and
never for one pair (in any number of time buckets) or pairs of the same length; that a large
consistent error is learned steadily and at least as far as a smaller one, also beyond the cap and
next to the implausibility bound; that misses move the correction further the more time the model
left; that one outcome on a long walk, and one deviating pair beside pairs that agree with the
model, hardly move the speed factor; the bounds; the decay;
the direction of each censored outcome; the weaker miss without live data; impossible outcomes;
that one outlier cannot drag the fit; that an edited profile does not bias the speed factor; the
attribution after a platform change; rounding; refusal; that the fit does not depend on the order
of the records; and, on random records within the contract (hypothesis), that the state is always
finite and within its bounds.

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
- **`safety_flags`:** the union of the segments' flags: `crowded`, `narrow_platform`,
  `level_crossing` (the path crosses train tracks at grade: rail, light rail or metro) and
  `tram_tracks` (it crosses tram tracks only). Only legal pedestrian ways are routed; a level
  crossing is legal, but always flagged. A change whose selected path has `level_crossing` has
  an unknown chance (`docs/risk-model.md`, decision M21); the other flags are warnings only
  (decision M5).
- **`segments`:** ordered, for the transfer-detail view.
- **`from_position_m` / `to_position_m`:** where the path leaves A and reaches B, as positions
  along the platforms' axes (the axis of `AccessPoint.position_m`, from `axis_start` to
  `axis_end`); null for same-platform paths and the heuristic. A path leaves A at one of its
  access points, which can lie beyond the platform's ends (below 0 or above `length_m`) where
  no train door is: the walk from a door to it runs along the axis. The engine uses them only with
  the trains' positions ("Trains on the platform").
- **Candidate paths:** first the pair's own, up to 4: the fastest path under each of the four
  default profiles, deduplicated. Profiles weigh stairs, escalators and distance differently,
  so the best path can differ. Then the fastest paths from each group of access points of A
  (`docs/station-coverage.md`, "PathFeatures"); none of them is faster than the pair's own
  best for a default profile, so with a default profile the first path with the least
  `pathTime` is always one of the first four.

## Heuristic fallback (engine; no artefact, or the pair is missing from it)

| Situation | horizontal_m | stairs | Note |
|---|---|---|---|
| Same platform stop, or stops of one mode whose codes have the same base number (`5`, `5a`, `5b`) | max(10, straight-line distance between the platform coordinates) | none | same physical platform |
| Different platforms, both rail | max(150, 1.5 × straight-line) | 6 m down + 6 m up | tunnel or bridge assumed |
| Different stops, both tram or bus (`STREET_MODES`, `HEURISTIC_STREET`, decisions M16 and M19) | max(30, 1.5 × straight-line) | none | street level |
| Any other pair: rail ↔ metro, metro ↔ metro, rail or metro ↔ tram or bus | max(200, 1.5 × straight-line) | 8 m down + 8 m up | metro usually deeper |

Stops of different modes never count as one physical platform, even with the same code (rail
platform 1 and tram stop 1 of one complex).

The rows read the stops' own modes (`Platform.mode`), not the modes of the trips that call there:
they describe the stops. A GTFS-NL stop served by both tram and bus is a tram stop in the
snapshot, so a bus at tram stop 5a and a tram at tram stop 5b use one physical platform. The
street row takes tram and bus stops alike, so it is the same whichever of those vehicles a change
uses. The gates, the door lead and the conservative defaults follow the trips' modes.

The straight-line distance is at most `HEURISTIC_MAX_STRAIGHT_M` (1,000 m). A platform without a
usable position (coordinates that are not finite, outside WGS84, or 0, 0, which GTFS-NL gives
some foreign platforms) counts as 0 m away, so the row's minimum applies.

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
2. Otherwise, **rail → rail** at a station with a known `standard_change_s` (NS's standard
   change time): that time. The snapshot builder takes `standard_change_s` from
   `data/official/ns-change-times.csv` (NS IFF `stations.dat`, decision D28) by the complex's
   IFF code; complexes the file does not list, and complexes without an IFF code, get `-1`
   (unknown) and go to step 3.
3. Otherwise the **default**: the mode's ModeConfig `conservative_change_s` within one mode
   (rail and bus 180 s, metro and tram 120 s), `cross_mode_change_s` (300 s) across modes (bus
   ↔ train, metro or tram included) or for a mode the configuration does not list; but **never
   less than the relaxed walk** (decision M18):
   `FLOOR_PROFILE`'s full personal `t_needed` for this platform pair, where `FLOOR_PROFILE` is
   the default relaxed profile counting the onward mode's door-close lead. That is
   `alight + onPlatform + path + gates + doorLead + reserve` of the personal model, with the
   best door, the fastest path for that profile and no calibration. The time does not depend on
   the time of day.

   Steps 1 and 2 never use the floor. It raises a default wherever the relaxed walk is longer;
   on the tram fixture's timetable (`tt2027_20261214_tram`), counting the pairs of two
   platforms of one mode in one complex:
   - **rail ↔ rail without an NS station time** (stations abroad): all 376 such pairs have
     heuristic geometry and go from 180 s to 225–441 s;
   - **metro ↔ metro without a station map**: all 118 heuristic pairs go from 120 s to
     278–362 s (Beurs, for example); 76 of the 188 mapped pairs go up as well, to at most 191 s;
   - **tram ↔ tram**, where a complex joins stop areas far apart (decision D31): 248 of 464
     heuristic and 220 of 1,262 mapped pairs, up to 704 s at Amsterdam Zuid, whose tram stops
     4251308 and 4234962 lie 481 m apart.

   A floored time is not an official one: its assumption (`official.relaxed-floor`) says it is
   Sprinter's walking estimate for a relaxed walker.

The NS change time already includes boarding, so no separate door lead is added. The returned
`TransferEstimate` puts the whole value in `breakdown.reserve`, with the assumption "official
NS-style change time" (or the rule that applied).

## Assumption codes (decision D27)

Each assumption of an estimate is an object: a stable `code`, its `params` and the English
`text` (`sprinter_contracts/texts.py` lists them with their types).

| Code | Parameters | Sentence |
|---|---|---|
| `best-door` | none | assumes you are at the best door … |
| `coach` | `coach`, `coaches`, `unit` (null when the units' order is not known), `units`, `source` (`ns` or `stop-board`) | assumes you ride in coach 3 of 8, counted from the front (unit 1 of 2), and leave by its door nearest the path; the train's position is … |
| `onward-door` | `source`, `unit` (null when no unit is needed or known), `units`, `coach` (the coach the next change advises when the units cannot be told apart; null otherwise) | assumes you board the onward train at its door nearest the path (of unit 2 of 2, which your next change needs); … |
| `heuristic-geometry` | none | estimated geometry: no station map for this platform pair |
| `lift` | none | uses a lift: no path with stairs or escalators exists |
| `gates` | `seconds` | includes 10 s to check out and in at the ticket gates or card readers (a change between train, metro, tram or bus) |
| `learned.speed` | `speedFactor` (2 decimals), `speedOutcomes` | includes a correction learned from your logged outcomes: speed ×… |
| `learned.speed-and-pair` | as above, `pairCorrectionS` (signed), `pairOutcomes`, `bucket` (the time bucket of the pair's correction) | … ; this platform pair at this time of day ±N s … |
| `calibration-wait` | `waitS`, `until` (epoch) | includes N s waiting until HH:MM … |
| `official.designated` | none | official NS-designated connection … (change rule type 0) |
| `official.timed` | none | official timed connection: the onward train may wait (type 1) |
| `official.minimum` | `seconds` | official minimum change time: N s (type 2) |
| `official.station-time` | `seconds`, `complexId`, `stationName` | official NS-style change time: N s (NS standard change time at …) |
| `official.default-for-mode` | `seconds`, `mode` | … (default for rail without an official station time) |
| `official.default-between-modes` | `seconds`, `fromMode`, `toMode` | … (change between rail and metro) |
| `official.relaxed-floor` | `seconds` (rounded), `defaultS` (the default it replaces) | no official change time here: 281 s is Sprinter's walking estimate for a relaxed walker, not an NS time (longer than the 120 s default) |

Outcome counts are rounded as the sentence shows them: one decimal below 10, whole numbers from
there.
