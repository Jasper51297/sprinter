# Timetable snapshot format

The snapshot is the timetable the routing engine searches. The builder makes it from GTFS
(`server/src/sprinter_data/snapshot/build.py`); `server/src/sprinter_data/snapshot/arrow_io.py`
writes and reads it, and the engine converts the tables it reads
(`server/src/sprinter_engine/snapshot.py`). Its readers are the API server, which loads the
current snapshot from its data volume and plans with it; the feed worker, which maps realtime
data onto its trips; the case resolver, the verification harness, the benchmark, the NS
baseline recorder and the station builder (which picks its target stations from it). The files
are not served to the app.

**Source of truth:** `SNAPSHOT_TABLES` in `server/src/sprinter_contracts/snapshot.py`; the writer
and the reader check every column against it. This document summarises the format; if it ever
disagrees with the code, the code wins.

## Layout

```
<snapshot>/
  manifest.json        SnapshotManifest: format_version 1, id, validity, source feed + sha256,
                       ModeConfig, file list
  complexes.arrow      station complexes (incl. NS standard change time when known, D28)
  complex_names.arrow  other names of complexes: merged stop areas named differently (D31)
  platforms.arrow      platform stops; '5', '5a', '5b' are separate rows; metro code = null
  routes.arrow         routes of enabled modes
  trips.arrow          trip *instances*: one row per (GTFS trip, service date)
  stop_events.arrow    stops with absolute UTC times, grouped by trip, ordered by seq
  change_rules.arrow   official change rules (GTFS transfers.txt <- NS IFF changes.dat)
```

The Arrow IPC files are uncompressed.

## Conventions

- **Times** are `uint32` UTC epoch seconds. Every GTFS time is converted once, in Python, using
  the GTFS rule "offset from local noon − 12 h of the service date". That conversion is tested
  on both DST days. The engine never sees local time.
- **References:** columns ending in `_idx` are 0-based row indices into another table.
- **No integer nulls.** Integer columns use `-1` for "none/unknown" where documented
  (`standard_change_s`, `from_trip_idx`, `to_trip_idx`, `min_transfer_time_s`). Only `utf8`
  columns may be nullable.
- **Trip instances:** `trip_id = "<gtfs_trip_id>@<YYYYMMDD>"`. The engine needs no calendar logic.
- **Grouping:** trip *t* owns `stop_events` rows `first_event .. first_event + event_count − 1`.

## Complexes (interchanges)

A complex is a set of platforms you can walk between, inside one interchange. It starts as a
GTFS stop area (`parent_station`). A stop area whose name names no place (GTFS-NL names some RET
metro stop areas "Onbekend") takes its stops' name, which GTFS-NL writes as "town, stop": the
stop's name when it starts with the town ("Maassluis, Maassluis Centrum" gives "Maassluis
Centrum"), otherwise the town and the stop's name ("Maassluis, Steendijkpolder" gives "Maassluis
Steendijkpolder"). It keeps "Onbekend" when its stops have different names or none that names a
place. The build report lists every renamed stop area (`BuildReport.renamed_stop_areas`). Then:

- a **metro-only stop area joins the nearest rail station within 250 m**;
- **stop areas with the same normalised name within 250 m merge**.

The merged complex takes the id, name, coordinates and NS code of one member: the stop area with
an NS code, else a rail stop area, else the one with the smallest id (decision D11). The build
report lists every merge (`BuildReport.merged_stop_areas`); the command line prints their
number.

`complex_names` holds the other names of each complex: every merged stop area whose name differs
from the complex's own name (compared without case and surrounding space) and is not a
placeholder, once per complex, sorted by complex and name. The station picker searches them
(`StationOption.aliases`). A snapshot written without this table loads with no other names.

`standard_change_s` is NS's standard change time of the complex's IFF code, from the change-times
file the caller passes in (`data/official/ns-change-times.csv`, decision D28); `-1` for complexes
without an IFF code or without an entry in that file. With a change-times file, the manifest's
`attribution` adds "Change times: NS IFF via NDOV Loket, CC0 1.0.". `ensure_snapshot` (fixtures,
`make verify`, `make codegen`) always reads the committed file and refuses a missing or invalid
one; its build stamp records the file's sha256, so a changed file rebuilds the snapshot.

## Guarantees checked on write (and, except the sort order, on read)

- Exactly the contract's columns, types and nullability.
- Each table sorted by its `sort_key`.
- Every `_idx` in range; `-1` only where documented.
- Every trip has ≥ 2 events. Its events are contiguous and belong to it, `departure ≥
  arrival`, and no stop arrives before the previous one departs.
- Every stop event belongs to a trip.
- The manifest lists a SHA-256 for each file; the reader verifies them.

## Contract sample

`data/fixtures/snapshots/contract-sample/` is a tiny synthetic snapshot (`make codegen`
regenerates it byte-for-byte). It contains a null platform code, a trip past midnight, `-1`
sentinels and a trip-specific "not allowed" rule.

`expected.json` lists values computed from the source rows, never read back from Arrow. The
reader tests (`server/tests/test_snapshot_io.py`) read the Arrow files and must reproduce them
exactly. The realtime, worker, NS and API tests load the sample as their timetable.

## Changing the format

1. Change `SNAPSHOT_TABLES` (and bump the format version if old snapshots become unreadable).
2. Run `make codegen` (schemas, contract sample).
3. Update the engine's conversion, `server/src/sprinter_engine/snapshot.py`, and its tests;
   `make check`.
