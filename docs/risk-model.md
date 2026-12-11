# Risk model (v1)

This is the contract between the **data** stream (which fits a `DelayModel` from history) and
the **engine** stream (which turns it into `pMake`). Decisions R1–R4 are in `docs/decisions.md`.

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

    Public holidays count as their weekday in v1.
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
- **Observed in the data (Sep-Nov 2026 fit):** the archive records early arrivals as delay 0,
  so the two negative bins are always empty; delays are whole minutes, so each sample sits on
  a bin's lower edge. About 4.8 M arrivals; 6,651 series_station_bucket, 1,638 station_bucket
  and 566 station entries pass `n >= 30`.

## Evaluation (engine)

1. **No delay model loaded**, or the inbound trip is **metro** (no history yet) → `pMake = null`,
   band `unknown`, driver `no-delay-history`.
2. **Heuristic geometry with no logged outcome** for the pair → `pMake = null`, band `unknown`,
   driver `heuristic-geometry`.
3. Otherwise, use the most specific entry with `n ≥ 30`: series_station_bucket → station_bucket
   → station → global.
   - `D` = inbound arrival delay in **whole minutes**, as the archive records it. A bin 60 s wide
     is a point mass at its lower edge; a wider bin spreads its share evenly over the whole
     minutes it contains (lower, lower + 60, …, upper − 60). So the 0–60 s bin means "on time"
     (D = 0), and [300, 420) means D = 300 or 360 s with equal weight.
   - `E` = model error, normal with mean 0 and variance `σ_model² + 300`. The 300 s² is the
     uniform ±30 s rounding of published minute times: the one place where rounding enters.
   - `pMake = P(D + E ≤ slack) = Σ over whole minutes d: P(D = d) × Φ((slack − d) / σ_E)`
     (an exact sum; no quadrature).
   - Onward delay is ignored (conservative).
4. **Bands:** p ≥ 0.9 `high`, p ≥ 0.7 `medium`, otherwise `low`.
5. **Live mode:** `D` is the realtime delay (a point value), and the residual σ is 30 s. The
   engine passes realtime only when the update covers the inbound arrival at the transfer stop
   (a delay given there or at an earlier stop) and is at most 60 s old (decision M9). The
   available time already uses realtime times, so `pMake = Φ(slack / √(σ_model² + 30²))`. Older
   data falls back to the history above, with the driver `realtime-stale`.
6. **Drivers** are always listed, most important first, e.g.:
   - `inbound-delay` (when the delay term dominates)
   - `model-uncertainty`
   - `platform-change-likely` (`p_platform_change ≥ 0.15`)
   - `platform-not-confirmed` (no realtime yet)
   - `official-change-not-allowed` (pass-1 rule type 3)
   - `onward-may-wait` (type 1 rule)
   - `official-only` (an official rule allows the change, but your profile says it does not fit:
     risk `unknown`). Its text names the rule: "allowed by an NS-designated connection" or
     "meets NS's change time (N s)", then what your profile needs for the time available.
   - `boards-after-whistle` (decision M11: the profile does not respect the whistle and the slack
     is shorter than the operator's door-close lead; the probability is kept). Only on tight
     transfers that your personal estimate made possible.

   Baseline (pass 1) and fallback transfers are always judged with your profile *as if it
   respected the whistle*, so their risk does not change with the switch.

## The bet

For an itinerary with tight transfers `i = 1..k`, each with `p_i` and fallback arrival `F_i`
(computed with the conservative model):

```
E[arrival] = Σ_i (Π_{j<i} p_j)(1 − p_i) F_i + (Π p_i) · arrival
expectedSavingS = baselineArrival − E[arrival]        (null if any p_i is null)
freeBet         = every F_i ≤ baselineArrival
```
