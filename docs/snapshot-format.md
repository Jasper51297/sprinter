# Timetable snapshot format (v1)

The snapshot is the timetable the phone searches offline. Python builds it from GTFS
(`server/src/sprinter_data/snapshot/build.py`) and writes it (`arrow_io.py`); the TypeScript engine reads it
(`web/engine/src/snapshot/decode.ts`).

**Source of truth:** `SNAPSHOT_TABLES` in `server/src/sprinter_contracts/snapshot.py`. The
TypeScript reader checks every column against a generated copy of it
(`web/contracts/src/generated/snapshot-tables.ts`). This document summarises the format; if it
ever disagrees with the code, the code wins.

## Layout

```
<snapshot>/
  manifest.json        SnapshotManifest: id, validity, source feed + sha256, ModeConfig, file list
  complexes.arrow      station complexes (incl. NS standard change time when known)
  platforms.arrow      platform stops; '5', '5a', '5b' are separate rows; metro code = null
  routes.arrow         routes of enabled modes
  trips.arrow          trip *instances*: one row per (GTFS trip, service date)
  stop_events.arrow    stops with absolute UTC times, grouped by trip, ordered by seq
  change_rules.arrow   official change rules (GTFS transfers.txt <- NS IFF changes.dat)
```

The Arrow IPC files are uncompressed (the JS reader does not support IPC compression). The HTTP
server compresses them in transit.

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

The merged complex keeps the id, name and NS code of the rail stop area. Rationale and the
measured distances: decision D11 in `docs/decisions.md`. The builder reports every merge.
`standard_change_s` is `-1` until the IFF station table is wired in.

## Guarantees checked on write (and on read in Python)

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
3. Update `decode.ts` and its tests; `make check`.
