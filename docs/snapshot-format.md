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
  platforms.arrow      platform stops; '5', '5a', '5b' are separate rows; code = null for
                       metro and most tram and bus stops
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
- **Stop types:** `pickup` and `drop_off` are the GTFS types 0–3 (anything else is refused).
  `timepoint` is 1 when the published times are exact and 0 when they are an estimate (GTFS
  `timepoint`); an empty value, or a feed without the column, counts as 1, and any value other
  than 0, 1 or empty fails the build. In GTFS-NL most bus stop times are estimates.

## Complexes (interchanges)

A complex is a set of platforms you can walk between, inside one interchange. It starts as a
GTFS stop area (`parent_station`). A stop area whose name names no place (GTFS-NL names some RET
metro stop areas "Onbekend") takes its stops' name, which GTFS-NL writes as "town, stop": the
stop's name when it starts with the town ("Maassluis, Maassluis Centrum" gives "Maassluis
Centrum"), otherwise the town and the stop's name ("Maassluis, Steendijkpolder" gives "Maassluis
Steendijkpolder"). It keeps "Onbekend" when its stops have different names or none that names a
place. The build report lists every renamed stop area (`BuildReport.renamed_stop_areas`).

Feed names reach the station picker, so each stop area's name, after that, must pass
`usable_name`: the rules of the station aliases file (`sprinter_contracts.aliases.AliasName`),
plain text of 1–60 code points without control, format or invisible characters. A stop area
whose name fails, or that has none, has no name: it joins no stop area by name, and a complex it
represents takes its stop-area id as its name (`shown_id`: every character outside `A–Z a–z 0–9
: . _ -` replaced by `_`, at most 100 characters; GTFS-NL's ids stay as they are). The build report lists these stop areas
(`BuildReport.unnamed_stop_areas`).

Each stop area has a mode from its platforms' modes (`area_mode`): rail when any platform is
rail, else metro when any is metro, else tram when any is tram, else bus. Then stop areas join
(`interchange_joins`, decisions D11, D31 and D32):

- a **metro stop area joins the nearest rail stop area within 250 m** (`METRO_TO_RAIL_M`,
  rule `metro-rail`);
- a **tram stop area joins the nearest rail stop area within 320 m** (`TRAM_TO_RAIL_M`,
  `tram-rail`), and one that joins no rail stop area **joins the nearest metro stop area within
  200 m** (`TRAM_TO_METRO_M`, `tram-metro`);
- a **bus stop area joins the nearest rail stop area within 150 m** (`BUS_TO_RAIL_M`,
  `bus-rail`), **or within 400 m when its name names a station** (`BUS_TO_STATION_M`,
  `bus-station`; `names_station`: the name without its town holds the whole word "station",
  "centraal", "CS" or "busstation", in any case, so "Stationsweg", "Stationsstraat" and
  "Stationsplein" do not count). One that joins no rail stop area **joins the nearest metro or
  tram stop area within 100 m** (`BUS_TO_STOP_M`, `bus-stop`), **or within 250 m when that stop
  area's name equals the bus stop area's name without its town** (`BUS_TO_SAME_STOP_M`,
  `bus-same-stop`). GTFS-NL names bus stop areas "town, stop" ("Amsterdam, Leidseplein") and
  tram and metro stop areas mostly "stop"; `stop_part` leaves out everything up to the first
  comma, and the names compare after `sprinter_data.names.normalise`;
- **stop areas with the same normalised name within 250 m join each other** (`SAME_NAME_M`,
  `same-name`), whatever their modes (the two sides of a street, for bus stops); a stop area
  without a name or with a placeholder name ("Onbekend") joins none by name.

Each rule picks the nearest stop area that meets it, at the smallest distance, then the one with
the smallest id; the first rule of a mode that finds one wins. Joins are transitive: a tram stop
area that joins a metro stop area is in the station that metro stop area joins, and two stop
areas with the same name are in one complex when either joins a station. A stop area joins one
of its own mode only by name, so bus stop areas never chain into one complex by distance.

Each stop area is compared only with those in its own and the eight neighbouring cells of a grid
at least 400 m wide (`GRID_CELL_M`, the largest radius), which holds every stop area within any
of the radii. The build fails when more than 1,000 stop areas lie in one cell and its neighbours
(`MAX_AREAS_NEAR`; GTFS-NL with buses has at most 41, the stations abroad it places at 0, 0,
and 37 elsewhere) or a stop area has no finite position, so the merge grows linearly with the
feed.

The merged complex takes the id, name, coordinates and NS code of one member, the
representative: the stop area with an NS code, else a rail stop area, else a metro stop area,
else a tram stop area, else a bus stop area, each time the one with the smallest id. A stop area
of a later mode never takes over a complex, so the complexes of a timetable without trams or
buses keep their ids when they are added (favourites store complex ids). The build report lists
every merged complex with its stop areas (`BuildReport.merged_stop_areas`) and every join with
its rule and distance (`BuildReport.area_joins`); one pair of stop areas can join by two rules
(a metro stop area next to its station with the same name: `metro-rail` and `same-name`). The
command line prints the number of merged complexes, the number of joins per rule and one line
per join.

On the feed of 2026-12-11 for Monday 14 to Friday 18 December 2026, 28,817 stop areas (27,513
of them bus) form 21,557 complexes; the bus rules join 435 bus stop areas by `bus-rail`, 61 by
`bus-station`, 219 by `bus-stop` and 33 by `bus-same-stop`, and 755 bus stop areas share a
complex with train, metro or tram platforms. Every complex of the timetable without buses keeps
its id, name and members.

`complex_names` holds the other names of each complex: every merged stop area whose name differs
from the complex's own name (compared after `sprinter_data.names.normalise`: without case,
width and extra whitespace) and is not a placeholder, once per normalised name, at most 10 per
complex (`MAX_OTHER_NAMES`, the maximum of the station aliases file; the first by name), sorted
by complex and name. The build report counts the other names left out beyond that
(`BuildReport.dropped_other_names`). The station picker searches them
(`StationOption.aliases`). A snapshot written without this table loads with no other names.

`standard_change_s` is NS's standard change time of the complex's IFF code, from the change-times
file the caller passes in (`data/official/ns-change-times.csv`, decision D28); `-1` for complexes
without an IFF code or without an entry in that file. With a change-times file, the manifest's
`attribution` adds "Change times: NS IFF via NDOV Loket, CC0 1.0.". `ensure_snapshot` (fixtures,
`make verify`, `make codegen`) always reads the committed file and refuses a missing or invalid
one; its build stamp records the file's sha256, so a changed file rebuilds the snapshot. Several
processes may ask it for the same directory at once (parallel tests, `make -j`): a file lock next
to the directory lets one build while the others wait and reuse the result, and the build goes
to a staging directory that replaces the old one only when it is complete.

## Texts a ride or platform shows

A route's `short_name` (GTFS `route_short_name`, the ride's line, decision D33), a trip's
`headsign` (`trip_headsign`), `product` (`trip_long_name`) and `train_number` (a rail trip's
`trip_short_name`), and a platform's `code` (`platform_code`) reach every search's lookup and the
app's labels. The builder (`feed_texts`) keeps each only when it is plain text
(`sprinter_contracts.common.plain_text`: no surrounding spaces, no control, format, private-use,
unassigned or invisible characters) of 1–24 code points for a line (`MAX_LINE_LENGTH`), 1–60
for a headsign or a product (as `usable_name`) and 1–16 for a platform code
(`MAX_PLATFORM_CODE_LENGTH`), and a train number only when it is 1–6 ASCII digits; any other
value is null. A platform whose code is left out has no code, so a realtime platform change
naming that code keeps the planned platform. The build report counts the distinct values left
out per text (`BuildReport.unusable_texts`: `line`, `headsign`, `product`, `platform code`,
`train number`). In the feed of 2026-12-11 the longest line has 17 code points (the replacement
buses' "Stopbus ipv trein"), the longest headsign 47, the longest product 19 and the longest
platform code 9 ("B15 - B17"), every rail train number is digits, and the only values left out
are one empty product and one empty platform code.

## Guarantees checked on write (and, except the sort order, on read)

- Exactly the contract's columns, types and nullability, and no null in a column the contract
  declares non-nullable (Arrow keeps nullability in the schema without enforcing it on the
  data, so the reader counts the nulls itself).
- Each table sorted by its `sort_key`.
- Every `_idx` in range; `-1` only where documented.
- Every trip has ≥ 2 events. Its events are contiguous and belong to it, `departure ≥
  arrival`, and no stop arrives before the previous one departs.
- Every stop event belongs to a trip.
- The manifest lists a SHA-256 for each file; the reader verifies them.

## In the engine

`sprinter_engine/snapshot.py` copies the tables into the engine's types without a Python object
per trip or stop event: the trips into a `TripTable` (numpy arrays, and `StringColumn`s holding
each distinct string once), the stop events into read-only numpy arrays (`StopEvents`; times as
float64). `read_snapshot` checks the references and the trips' event runs on the columns as
numpy arrays, and the writer checks the order of tables with numeric sort keys the same way.
The snapshot keeps no reference to the Arrow tables, so their memory is freed once the engine is
built. The feed worker keeps what it needs for realtime matching (`SnapshotIndex`) the same way.

## Realtime overlay file

The worker writes the realtime overlay to `<runtime>/overlay.arrow` about once a minute
(atomically: a temporary file renamed over it); the API reads it. It is one uncompressed Arrow
IPC file whose table follows `OVERLAY_TABLE` in `server/src/sprinter_contracts/realtime.py`,
with the header (`OverlayHeader`: format version, `as_of`, `snapshot_id`, the feeds and when
they were fetched) as JSON in the schema metadata under `sprinter.overlay`.

| Column | Type | Meaning |
|---|---|---|
| `trip_id` | utf8 | snapshot trip instance id (`<gtfs_trip_id>@<YYYYMMDD>`) |
| `cancelled` | uint8 | 1 when the trip is cancelled (the same on all its rows) |
| `seq` | int32 | GTFS `stop_sequence` of the updated stop; -1 = the row has no stop update |
| `arrival_delay_s`, `departure_delay_s` | int32 | delays, -3600 to 86400 s (0 when not known) |
| `arrival_delay_known`, `departure_delay_known` | uint8 | 1 when the row gives that delay |
| `actual_platform_code` | utf8, nullable | the platform now assigned, when it differs from planned |
| `skipped` | uint8 | 1 when the trip skips the stop |

One row per stop update, sorted by trip id and seq; each trip appears once and each seq once per
trip, and a trip update without stop updates (a cancelled trip) is one row with seq -1. The
writer (`sprinter_data/realtime/overlay_file.write_overlay`) refuses an overlay that breaks these
rules. The reader (`read_overlay`) reads only a regular file (opened without blocking and
checked on the open descriptor, so a FIFO is refused at once), with one read of at most 64 MiB +
1 byte, and refuses a file larger than 64 MiB. Before it decodes any record batch it refuses a schema or
header that does not match (from the file's footer, and the same schema at the start of its
stream), and, from the metadata alone of the schema message and each record batch message, a
metadata version other than V5 or any message custom metadata (a V4 message can name a body
compression there, `ARROW:experimental_compression`, which Arrow honours), a compressed body
(Arrow IPC `BodyCompression`; the writer writes V5 messages without either), more than 64
record batches, more than
2,000,000 rows in total (`MAX_OVERLAY_ROWS`) and a stream whose batches differ in number from
the footer's. It decodes exactly the messages it checked, then refuses Arrow buffers that do
not pass Arrow's full validation (string offsets out of range or decreasing, text that is not
UTF-8; checked before any column is read), nulls where the contract allows none, rows of one
trip that are not consecutive, stops out of order, and delays out of range. It returns the engine's
`OverlayColumns` straight from the Arrow columns. A synthetic overlay with every trip running
between 07:00 and 10:00 on a weekday nationwide (27,936 trips, 548,207 stop updates) is a
23 MB file, read and validated in about 25 ms on the development machine.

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
