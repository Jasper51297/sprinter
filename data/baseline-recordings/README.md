# NS baseline recordings

Normalised answers from NS's own planner (Reisinformatie API `trips` v3), recorded for 50
seeded-random train-only station pairs and replayed offline by `make verify` (decision D13;
`docs/verification.md`, "Baseline comparison"). Written by `make verify-record`
(`server/src/sprinter_data/ns/baseline.py`).

- **Recorded:** 2026-12-11, for fixture `tt2027_20261214` (service dates 2026-12-14 and -15).
  NS cannot plan in the past, so these cannot be re-recorded after those dates; a new fixture
  needs a new set.
- **Draw:** seed `20261214`. Stations are the fixture's rail complexes with an NS code that NS
  lists as Dutch (`/api/v2/stations`, `land = NL`): 393 stations (`make verify-record` prints
  this count). Each pair gets a departure time between 06:00 and 21:00 local on one of the
  fixture dates.
- **One file per query:** `<from>-<to>-<YYYYMMDDHHMM>.json` (lowercase IFF codes, local query
  time), in the `BaselineRecording` contract.
- **Normalisation:** planned times only (epoch seconds), train numbers in leg order, NS's
  transfer count. Walking legs are ignored. Dropped: itineraries NS marks as not possible, with a
  cancelled leg, or with any non-train public-transport leg.
- **Content:** public timetable data only; no personal data.
