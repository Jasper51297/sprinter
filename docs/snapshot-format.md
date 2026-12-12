# Timetable snapshot format

The snapshot is the timetable both routing engines search. Python builds it from GTFS
(`server/src/sprinter_data/snapshot/build.py`) and writes and reads it
(`server/src/sprinter_data/snapshot/arrow_io.py`); the Python engine converts the tables it reads
(`server/src/sprinter_engine/snapshot.py`). The TypeScript engine decodes the files itself
(`web/engine/src/snapshot/decode.ts`) for the parity check. The API server loads the current
snapshot from its data volume and plans with it; the files are not served to the app.

**Source of truth:** `SNAPSHOT_TABLES` in `server/src/sprinter_contracts/snapshot.py`. The
TypeScript reader checks every column against a generated copy of it
(`web/contracts/src/generated/snapshot-tables.ts`). This document summarises the format; if it
ever disagrees with the code, the code wins.

## Layout

```
<snapshot>/
  manifest.json        SnapshotManifest: format_version 1, id, validity, source feed + sha256,
                       ModeConfig, file list
  complexes.arrow      station complexes (incl. NS standard change time when known)
  platforms.arrow      platform stops; '5', '5a', '5b' are separate rows; metro code = null
  routes.arrow         routes of enabled modes
  trips.arrow          trip *instances*: one row per (GTFS trip, service date)
  stop_events.arrow    stops with absolute UTC times, grouped by trip, ordered by seq
  change_rules.arrow   official change rules (GTFS transfers.txt <- NS IFF changes.dat)
```

The Arrow IPC files are uncompressed (the JS reader does not support IPC compression). The API
server gzips responses in transit.

## Conventions

- **Times** are `uint32` UTC epoch seconds. Every GTFS time is converted once, in Python, using
  the GTFS rule "offset from local noon − 12 h of the service date". That conversion is tested
  on both DST days. The engine never sees local time.
- **References:** columns ending in `_idx` are 0-based row indices into another table.
- **No integer nulls.** Integer columns use `-1` for "none/unknown" where documented
  (`standard_change_s`, `from_trip_idx`, `to_trip_idx`, `min_transfer_time_s`). Arrow's JS
  reader ignores null bitmaps on typed arrays, so a null would silently read as 0. Only `utf8`
  columns may be nullable.
- **Trip instances:** `trip_id = "<gtfs_trip_id>@<YYYYMMDD>"`. The engine needs no calendar logic.
- **Grouping:** trip *t* owns `stop_events` rows `first_event .. first_event + event_count − 1`.

## Complexes (interchanges)

A complex is a set of platforms you can walk between, inside one interchange. It starts as a
GTFS stop area (`parent_station`), then:

- a **metro-only stop area joins the nearest rail station within 250 m**;
- **stop areas with the same normalised name within 250 m merge**.

The merged complex takes the id, name, coordinates and NS code of one member: the stop area with
an NS code, else a rail stop area, else the one with the smallest id (decision D11). The build
report lists every merge (`BuildReport.merged_stop_areas`); the command line prints their
number. The builder writes `standard_change_s = -1` for every complex: NS station change times
are not loaded.

## Guarantees checked on write (and, except the sort order, on read in Python)

- Exactly the contract's columns, types and nullability.
- Each table sorted by its `sort_key`.
- Every `_idx` in range; `-1` only where documented.
- Every trip has ≥ 2 events. Its events are contiguous and belong to it, `departure ≥
  arrival`, and no stop arrives before the previous one departs.
- Every stop event belongs to a trip.
- The manifest lists a SHA-256 for each file. The Python reader verifies them; the app verifies
  them before decoding.

## Contract sample

`data/fixtures/snapshots/contract-sample/` is a tiny synthetic snapshot (`make codegen`
regenerates it byte-for-byte). It contains a null platform code, a trip past midnight, `-1`
sentinels and a trip-specific "not allowed" rule.

`expected.json` lists values computed from the source rows. The TypeScript test decodes the
Arrow files and must reproduce them exactly: that is the cross-language contract test.

## Changing the format

1. Change `SNAPSHOT_TABLES` (and bump the format version if old snapshots become unreadable).
2. Run `make codegen` (schemas, TS constants, contract sample).
3. Update both readers, `web/engine/src/snapshot/decode.ts` and
   `server/src/sprinter_engine/snapshot.py`, and their tests; `make check`.
