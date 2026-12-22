# Station maps

Walking paths between the platforms of every station complex with two or more platforms, at
least one of them a train, metro or tram platform, built from OpenStreetMap by `make stations`
for the targets in `data/fixtures/station-targets/targets.csv` (method, gates and coverage:
`docs/station-coverage.md`). A map routes every ordered pair of its platforms except two bus
stops.

| File | Content |
|---|---|
| `stoparea_*.json` | One station artefact per complex (contract `server/src/sprinter_contracts/station.py`; path semantics `docs/transfer-model.md`). The engine reads these. |
| `transfer-times.csv` | One row per ordered platform pair of every artefact, except pairs of two bus stops. |
| `coverage.csv` | One row per artefact. |
| `stop-boards.csv` | One row per NS stop board of every platform. |
| `overrides/` | Corrections checked on site (`docs/station-coverage.md`, "Overrides"). |

`make stations` writes the artefacts and then the three tables from the artefacts.
`server/tests/test_station_artefacts.py` fails when a table differs from what the artefacts give.

**Licence.** Map data © OpenStreetMap contributors, ODbL 1.0
(<https://www.openstreetmap.org/copyright>). The artefacts and the three tables, stop boards
included, are a derived database of OpenStreetMap, and share-alike applies to them.

## Terms

- **Best path** of a profile: the path the engine's personal model uses for that profile, the
  one with the least `pathTime` (`docs/transfer-model.md`). Paths with a lift only count when
  the pair has no path without one.
- **Default profiles:** relaxed, brisk, running and sprint with the values of decision M1
  (`server/src/sprinter_engine/profiles.py`).
- **Position** along a platform: distance in metres along the platform's axis, from
  `axis_start` (position 0) towards `axis_end` (`length_m`), both in its artefact.
  `[0, length_m]` is where the platform's trains stand; a point beyond its start is negative, one
  beyond its end is above `length_m` (an access point on the head of a terminus, or on the next
  section).
- **Stop board:** an NS stop board (OSM `railway:signal:stop=NL:304`) at the platform's track.
  A train with at most one of its coach counts stops with its front at it (decision D30).

## transfer-times.csv

Rows are ordered by station name, then by platform (by number: 2, 5, 5a, 10; platforms
without a code last).

| Column | Meaning |
|---|---|
| `station` | IFF code of the station; the complex id for a complex without one (metro, tram and bus only) |
| `name` | Station name |
| `from`, `to` | Platform code; a platform without a code (metro, most tram and bus stops) is `metro <stop id>`, `tram <stop id>` or `bus <stop id>` |
| `from_id`, `to_id` | GTFS stop ids of the platforms |
| `geometry` | `osm` or `osm+manual` (an override is used): the artefact has paths for the pair. `heuristic`: it has none, and the engine uses its heuristic geometry (risk unknown, decision R3) |
| `reason` | Why a `heuristic` row has no path: `unmapped` (a platform has no OSM platform), `no-path` (OSM does not connect the platforms), or `gate-platform-far`, `gate-platform-ambiguous`, `gate-sanity`, `gate-detour`, `gate-slow` (a plausibility gate rejected a platform's match or every path of the pair). Empty for mapped pairs. |
| `horizontal_m` | Walking distance on the flat of the running profile's best path, m |
| `stairs_up_m`, `stairs_down_m` | Summed rise of the stairs up and down on that path, m |
| `escalators`, `lifts` | Escalators and lift rides on that path |
| `flags` | On that path, separated by `;`: the safety flags `level_crossing` (crosses train tracks at a level crossing: rail, light rail or metro; a change over it has an unknown chance), `tram_tracks` (crosses tram tracks only), `crowded`, `narrow_platform`; `lift_only` (every path of the pair needs a lift); `rise_estimated` (a stair or escalator rise is estimated from its mapped length); `direction_unknown` (OSM does not say which way a stair or escalator goes) |
| `relaxed_s`, `brisk_s`, `running_s`, `sprint_s` | Walking time of each default profile on its own best path, s: the walk on both platforms (`on_platform_default_m` at the profile's flat pace) plus `pathTime`, as the personal model computes them. **Walking only:** getting off, the personal reserve, the door-close lead, ticket gates and calibration are not included. |

## coverage.csv

Rows are ordered by station name.

| Column | Meaning |
|---|---|
| `station`, `name` | As in `transfer-times.csv` |
| `complex_id` | Complex id in the timetable snapshot (also the artefact's file name) |
| `coverage` | `osm-routed` (every platform mapped, every pair it routes has a path), `osm-partial` (some pairs have paths), `heuristic` (none) |
| `platforms`, `mapped` | GTFS platforms of the complex; of those, matched to an OSM platform |
| `pairs`, `routed` | Ordered platform pairs the map routes (all but pairs of two bus stops); of those, with OSM paths |
| `rise_estimated` | Routed pairs whose running best path has a rise estimated from mapped length |
| `rise_estimated_share` | `rise_estimated` / `routed`, two decimals; empty without routed pairs |
| `direction_unknown` | Routed pairs whose running best path has a stair or escalator of unknown direction |
| `lift_only` | Routed pairs that only a lift connects |
| `level_crossing` | Routed pairs whose running best path crosses train tracks at a level crossing |
| `tram_tracks` | Routed pairs whose running best path crosses tram tracks |
| `gate_platform_far`, `gate_platform_ambiguous` | Platforms whose OSM match that gate rejected |
| `gate_sanity`, `gate_detour`, `gate_slow` | Ordered pairs that gate rejected |
| `stop_boards` | Stop boards on the station's platforms (a board for both directions counts twice) |
| `platforms_with_boards` | Platforms with at least one stop board |

## stop-boards.csv

Rows are ordered by station name, then by platform as in `transfer-times.csv`, then by
position.

| Column | Meaning |
|---|---|
| `station`, `name`, `complex_id` | As in `coverage.csv` |
| `platform` | Platform code |
| `position_m` | Position of the board along the platform, m (negative before position 0) |
| `carriages` | Coach counts on the board, separated by `;` |
| `direction` | `increasing`: for trains travelling towards larger positions; `decreasing`: the other way |
| `track_ref` | The track number OSM gives the board's track; empty when the board was matched as the board of the only track beside the platform |
