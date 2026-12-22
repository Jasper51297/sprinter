# Risk model

This is the contract between the delay-model fit (`server/src/sprinter_data/delays/`, which
fits a `DelayModel` from history) and the routing engine (`server/src/sprinter_engine/risk/`,
which turns it into `pMake`). Decisions R1–R4 are in `docs/decisions.md`.

## Fitting (Python, monthly)

- **Source:** the Rijden de Treinen train archive (CC BY 4.0). Use the most recent 3 complete
  months.
- **Sample:** one per *arrival* of a train at a station. Skip cancelled stops and stops without
  an arrival. `delay_s = 60 × arrival delay in minutes`.
- **Keys:**
  - `series = str(int(train_number) // 100 * 100)`, e.g. 3567 → `"3500"`, 28527 → `"28500"`.
  - `station`: the NS/IFF code, lowercase (`rtd`).
  - `bucket`, from the *planned* arrival in local time:
    - `weekday-peak`: Mon–Fri 06:30–09:00 and 16:00–18:30
    - `weekday-offpeak`: other weekday times
    - `weekend`: Sat–Sun

    Public holidays count as their weekday.
- **Bins:** `bin_edges_s = [-300, -60, 0, 60, 120, 180, 240, 300, 420, 600, 900, 1800, 7200]`
  (12 bins). Values outside are clipped into the first or last bin.
- **Levels:** `series_station_bucket`, `station_bucket`, `station`, `global`. Emit an entry only
  when `n ≥ 30`; `global` is always emitted.
- **`p_platform_change`:** the share of arrivals whose actual platform differs from the planned
  one. Emitted on `station_bucket` and `station` entries.
- **Output:** `data/models/delay-model.json` (`DelayModel` contract), with `source` naming the
  archive and its licence.
- **Build:** `make delay-model` downloads the three latest published months
  (`https://opendata.rijdendetreinen.nl/public/services/services-YYYY-MM.csv.gz`, into
  `data/raw/rdt/`, gitignored) and fits them (`server/src/sprinter_data/delays/`).
- **The archive's data:** it records early arrivals as delay 0, so the two negative bins are
  empty; delays are whole minutes, so each sample sits on a bin's lower edge. The committed
  `data/models/delay-model.json` (months 2026-09 to 2026-11) holds about 4.8 M arrivals in its
  `global` entry and 6,651 series_station_bucket, 1,638 station_bucket and 566 station entries;
  `make delay-model` prints these counts for the model it fits.

## Evaluation (engine)

1. **The walk crosses train tracks at a level crossing** (decision M21): the selected path of the
   estimate the change uses (`TransferEstimate.safety_flags`) holds `level_crossing` → `pMake =
   null`, band `unknown`, driver `level-crossing`, first among the risk model's drivers,
   whatever the slack and in live mode too. On a change of a search's itinerary only the
   drivers the search adds (`official-only`, `estimate-short`, `boards-after-whistle`) come
   before it. The barriers may close for the very train being run to. A walk that crosses tram
   tracks only (`tram_tracks`) keeps its chance; the flag is a warning (decision M5). This holds for every change the risk model assesses: a bet's, an official
   option's and a refined itinerary's.
2. **No delay model loaded**, or the inbound trip is of **any mode but rail** (metro, tram,
   bus; the delay model covers rail only, decisions R2, D31 and D32) → `pMake = null`, band
   `unknown`, driver `no-delay-history` (variant `no-model`, `metro`, `tram`, `bus`, or
   `other-mode` with the mode as a parameter). This holds in live mode too: a realtime delay
   never makes such a change known. **The onward trip is a bus boarded at a stop that is not a
   timing point** (GTFS `timepoint` 0, `stop_events.timepoint` in the snapshot; decision D32):
   its published time there is an estimate and it may leave early → `pMake = null`, band
   `unknown`, driver `bus-time-approximate`, whatever the slack and in live mode too. Only the
   boarding stop counts; an onward trip of another mode keeps its chance at such a stop.
3. **Heuristic geometry with fewer than one logged outcome** for the pair: the calibration's
   age-weighted counts summed over the time buckets are below 1 (`KNOWN_GEOMETRY_OUTCOMES`), so one
   years-old outcome is not enough → `pMake = null`, band `unknown`, driver `heuristic-geometry`. **The only path needs a lift**
   (decision M4) → `pMake = null`, band `unknown`, driver `lift-required`. **The estimate uses a
   train position that is not validated** (decision D30: a stop-board position while
   `STOP_BOARD_RISK_KNOWN` is false, or an NS position with fewer than `TRUSTED_ALIGN_ITEMS` (4)
   agreeing items; `docs/transfer-model.md`) → `pMake = null`, band `unknown`, driver
   `position-unvalidated`, one per source. Only an itinerary refined with the trains' positions
   has such an estimate.
4. Otherwise, use the most specific entry with `n ≥ 30`: series_station_bucket → station_bucket
   → station, else the global entry (with any `n > 0`). With no usable entry at all →
   `pMake = null`, driver `no-delay-history`.
   - `D` = inbound arrival delay in **whole minutes**, as the archive records it. A bin 60 s wide
     is a point mass at its lower edge; a wider bin spreads its share evenly over the whole
     minutes it contains (lower, lower + 60, …, upper − 60). So the 0–60 s bin means "on time"
     (D = 0), and [300, 420) means D = 300 or 360 s with equal weight.
   - `E` = model error, normal with mean 0 and variance `σ_model² + 300`. The 300 s² is the
     uniform ±30 s rounding of published minute times: the one place where rounding enters.
   - `pMake = P(D + E ≤ slack) = Σ over whole minutes d: P(D = d) × Φ((slack − d) / σ_E)`
     (an exact sum; no quadrature).
   - Onward delay is ignored (conservative).
5. **Bands:** p ≥ 0.9 `high`, p ≥ 0.7 `medium`, otherwise `low`.
6. **Live mode:** `D` is the realtime delay (a point value), and the residual σ is 30 s. The
   engine passes realtime only when the update covers the inbound arrival at the transfer stop
   (a delay given there or at an earlier stop) and is at most 60 s old (decision M9). The
   available time already uses realtime times, so `pMake = Φ(slack / √(σ_model² + 30²))`. Older
   data falls back to the history above, with the driver `realtime-stale`.
7. **Drivers** are always listed, most important first, e.g.:
   - `inbound-delay` (when the delay term dominates)
   - `model-uncertainty`
   - `platform-change-likely` (`p_platform_change ≥ 0.15`; an inbound train only: the share
     comes from NS train statistics, so a metro, tram, bus or other ride never has it)
   - `platform-not-confirmed` (no realtime covers the inbound arrival, or a realtime platform
     code could not be resolved)
   - `realtime-stale` (realtime older than 60 s)
   - `official-change-not-allowed` (pass-1 rule type 3)
   - `onward-may-wait` (type 1 rule)
   - `official-only` (an official rule allows the change, but your profile says it does not fit:
     risk `unknown`). Its text names the rule: "allowed by an NS-designated connection" or
     "meets NS's change time (N s)", then what your profile needs for the time available.
   - `boards-after-whistle` (decision M11: the change needs boarding after the whistle; the
     probability is kept). With a profile that does not respect the whistle: the slack is shorter
     than the operator's door-close lead. With one that does (its estimate holds the lead): the
     slack is negative, which only an itinerary refined with the trains' positions can have. Its
     seconds into the lead are capped at the lead. Only on tight transfers that your personal
     estimate made possible.
   - `estimate-short` (your estimate is longer than the time available, so the slack is
     negative; only a change of an itinerary refined with the trains' positions, which keeps it
     with its chance at that slack). Listed first.

   Baseline (pass 1) transfers, including those of a `fallbackFrom` itinerary, are always
   judged with your profile *as if it respected the whistle*, so their risk does not change with
   the switch.
8. **Codes** (decision D27). Each driver has a `code` and `params` next to its English `detail`
   (`sprinter_contracts/texts.py` lists them with their types; numbers are the rounded ones the
   sentence shows):

   | Code | Parameters |
   |---|---|
   | `inbound-delay.history` | `level` (the histogram's level, e.g. `station_bucket`), `samples`, `bucket` (its time bucket, e.g. `weekday-peak`; null for the `station` and `global` levels) |
   | `inbound-delay.realtime` | `delayS` |
   | `model-uncertainty` | `sigmaS`, `geometry` |
   | `heuristic-geometry.no-outcomes`, `heuristic-geometry.few-outcomes` | none |
   | `no-delay-history.no-model`, `no-delay-history.metro`, `no-delay-history.tram`, `no-delay-history.bus`, `no-delay-history.no-entry` | none |
   | `no-delay-history.other-mode` | `mode` (the inbound trip's mode, e.g. `ferry`) |
   | `bus-time-approximate` | none |
   | `level-crossing` | none |
   | `platform-not-confirmed`, `lift-required`, `official-change-not-allowed`, `onward-may-wait` | none |
   | `platform-change-likely` | `percent` |
   | `realtime-stale` | `ageS` |
   | `official-only.designated` | `personalS`, `availableS` |
   | `official-only.change-time` | `officialS`, `personalS`, `availableS` |
   | `official-only.designated-no-path` | none |
   | `official-only.change-time-no-path` | `officialS` |
   | `boards-after-whistle` | `intoS` (seconds into the lead, at most the lead), `leadS` (the door-close lead) |
   | `estimate-short` | `shortS` (seconds your estimate is longer than the time available) |
   | `position-unvalidated` | `source` (`ns` or `stop-board`: where the position that is not validated comes from) |

## The bet

For an aggressive itinerary with tight (or official-only) transfers `i = 1..k`, each with `p_i`
and fallback arrival `F_i` (computed with the conservative model), and `baselineArrival` the
earliest arrival of a pass-1 journey leaving no earlier:

```
pMake                   = Π p_i                                   (null if any p_i is null)
savingIfMadeS           = baselineArrival − arrival
costIfMissedVsBaselineS = max_i F_i − baselineArrival             (null if any F_i is missing)
E[arrival]              = Σ_i (Π_{j<i} p_j)(1 − p_i) F_i + (Π p_i) · arrival
expectedSavingS         = baselineArrival − E[arrival]            (null if any p_i or F_i is missing)
freeBet                 = every F_i exists and F_i ≤ baselineArrival
```

An itinerary without a `baselineArrival` has no bet (`null`). In a depart-after query
`lateIfMissedS` is always null. A change that is neither tight nor official-only does not enter
the bet, whatever its own chance: a relaxed change over a level crossing (`level-crossing`) or
onto a bus at an estimated time (`bus-time-approximate`) leaves the bet's chance known.

**A fallback carries no risk.** `F_i` is the arrival of the fallback's journey as planned; its own
changes are official-style ones (the conservative model) and get no chance, so the bet counts a
fallback as certain. In particular, a fallback whose first boarding is a bus at a stop that is
not a timing point (where an onward bus would get `bus-time-approximate`) is not flagged: neither
the fallback nor the bet says that this bus may leave that stop early. Likewise, a fallback's
change over a level crossing (where a change would get `level-crossing`) counts as certain. A fallback boards only
trips of the modes the search chose (decision D34).

**Arrive by** (decision D24). The reference is the latest official option: the latest pass-1
departure `baselineDeparture` arriving by the `deadline`, with its arrival `baselineArrival`. For
an aggressive itinerary leaving at `departure` (later than `baselineDeparture`):

```
pMake                   = Π p_i                                   (null if any p_i is null)
savingIfMadeS           = departure − baselineDeparture
lateIfMissedS           = max_i F_i − deadline                    (null if any F_i is missing)
costIfMissedVsBaselineS = max_i F_i − baselineArrival             (null if any F_i is missing)
E[lateness]             = Σ_i (Π_{j<i} p_j)(1 − p_i) max(0, F_i − deadline)
expectedSavingS         = savingIfMadeS − E[lateness]             (null if any p_i or F_i is missing)
freeBet                 = every F_i exists and F_i ≤ deadline
```

The itinerary itself arrives by the deadline, so making every transfer costs no lateness.
Without an official option arriving in time, `savingIfMadeS`, `costIfMissedVsBaselineS` and
`expectedSavingS` are null and the other fields are as above.

**The refined bet** (decision D30). When an itinerary is opened with the trains' positions
(`POST /api/coach`), each change's `p_i` is assessed again by the same risk model from the slack
of the estimate that uses the positions, and the bet is computed again with the formulas above
(the same code). The fallbacks `F_i` are those the search found; a change that needs one and had
none (it became tight or official-only) gets the conservative continuation the search would
find, on the modes the search chose (the request's `modes`, decision D34). The reference is the one the search used: `baselineArrival` = the itinerary's arrival + its `savingS` (leaving after), or,
arriving by, `baselineDeparture` = its departure − its `savingS` and `baselineArrival` = a
fallback's arrival − its `costVsBaselineS` (unknown, and so `costIfMissedVsBaselineS` null, when
no fallback has both). A change that the positions make longer than the time available, while
the official time does not fit either, keeps a negative slack: its `p_i` is the risk model's
chance at that slack, with the drivers `estimate-short` and (on a bet) `boards-after-whistle`.
When realtime data cancels a ride of the itinerary or skips one of its stops, nothing is
computed again.
