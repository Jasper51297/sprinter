# Station coverage in OpenStreetMap

How the station builder (`server/src/sprinter_data/osm/`) turns OpenStreetMap into one station
map (`StationArtefact`) per complex in `data/stations/`, what it checks, and what the current
maps cover. The contract and the path semantics are in `docs/transfer-model.md` ("PathFeatures
semantics"); the column meanings of the two tables are in `data/stations/README.md`.

- **Targets:** every complex with two or more platforms in the snapshot of fixture
  `tt2027_20261214` (complex = interchange, D11): 535 of 677 complexes (142 have one platform).
  Metro-only complexes have no IFF code and are named by complex id (`stoparea:617455`).
  `targets.load_targets` picks them; `--stations` picks a subset by IFF code or complex id.
- **Source:** one Geofabrik `netherlands-latest.osm.pbf` for every map: replication timestamp
  **2026-12-14T21:21:21Z**, 1,416,803,195 bytes, sha256 `8b9c2d38…75740` (every artefact
  records `osm_timestamp` and `source_sha256`; `docs/data-sources.md` §7 has the full hash).
- **Clip:** everything within 400 m of the complex centre or of any of its GTFS platforms whose
  position GTFS gives. GTFS-NL gives (0, 0) for stops it has no position for (84 platforms of
  stations abroad); those are no clip anchor and are left unmapped.
- **Regenerate:** `make osm-download` (once; an interrupted transfer resumes), then
  `make stations` (every target, then both tables) or `make station STATION=rtd` (one
  station by IFF code or complex id, then both tables from all artefacts). Clipping all targets
  takes a few minutes and up to about 2.5 GiB of memory; building them takes about a minute
  with the default 8 worker processes (`--jobs`). A full build removes the artefacts of
  complexes that are no longer targets. `make osm-survey` (optionally `STATION=rtd,ut`) prints
  the per-station survey as Markdown: platform mapping, network counts, gate rejections, flags
  and gaps.

## Nationwide summary

Counts from `data/stations/coverage.csv` and `transfer-times.csv` (OSM of 2026-12-14):

| Coverage | Complexes | rail only | metro only | rail + metro |
|---|---|---|---|---|
| `osm-routed`: every platform mapped, every ordered pair has a path | 335 | 275 | 53 | 7 |
| `osm-partial`: some pairs have paths | 29 | 18 | 2 | 9 |
| `heuristic`: no pair has a path | 171 | 132 | 39 | 0 |
| total | 535 | 425 | 94 | 16 |

Of the 171 `heuristic` complexes, 58 are stations abroad (Germany, Belgium) that Dutch trains
serve: the Netherlands extract holds no data for them.

- **Platforms:** 1,150 of 1,450 GTFS platforms are matched to an OSM platform.
- **Pairs:** 3,710 of the 4,696 ordered platform pairs have OSM paths (geometry `osm`); the
  other 986 use the engine's heuristic. By reason (`reason` column): 472 involve an unmapped
  platform, 236 have no OSM path between mapped platforms, and 278 were rejected by a gate
  (below).
- **Walking time** (running profile, `onPlatform + pathTime`, pairs that need no lift): median
  35 s, 90th percentile 66 s.
- **Flags** on the running profile's best path of the routed pairs (kept): a rise estimated
  from mapped length in 904 pairs at 56 stations; a stair or escalator of unknown direction in
  184 pairs at 17 stations; only a lift connects 106 pairs at 11 stations (risk unknown,
  decision M4); a level crossing in 236 pairs at 103 stations (legal, flagged, M5).

The largest stations (all rows: `data/stations/coverage.csv`):

| Station | Platforms | Mapped | Pairs routed | Coverage | What rests on estimates or was rejected |
|---|---|---|---|---|---|
| Amsterdam Centraal (asd) | 27 | 25 | 600/702 | `osm-partial` | metro line 52: `platform-ambiguous` (2 stops, two side platforms); 65 % of best paths have an estimated rise |
| Rotterdam Centraal (rtd) | 16 | 16 | 240/240 | `osm-routed` | metro escalators: direction unknown (78 pairs); 42 % estimated rise |
| Utrecht Centraal (ut) | 16 | 16 | 240/240 | `osm-routed` | none |
| Zwolle (zl) | 15 | 13 | 156/210 | `osm-partial` | 13: `platform-far` (83 m); 4: no OSM platform with that ref |
| Den Haag Centraal (gvc) | 13 | 13 | 136/156 | `osm-partial` | 1 ↔ 2–11: `slow` (20 pairs, an outside route); 12: lift only (24 pairs); 91 % estimated rise |
| Amsterdam Sloterdijk (ass) | 12 | 12 | 132/132 | `osm-routed` | 12 % estimated rise |
| 's-Hertogenbosch (ht) | 11 | 11 | 110/110 | `osm-routed` | none |
| Arnhem Centraal (ah) | 10 | 10 | 90/90 | `osm-routed` | none |
| Dordrecht (ddr) | 10 | 10 | 90/90 | `osm-routed` | 18 % estimated rise |
| Leiden Centraal (ledn) | 10 | 10 | 90/90 | `osm-routed` | none |
| Amersfoort Centraal (amf) | 8 | 7 | 42/56 | `osm-partial` | 5b: `platform-far` (142 m; the GTFS stop lies in OSM's 5a) |
| Amsterdam Bijlmer ArenA (asb) | 8 | 8 | 16/56 | `osm-partial` | platforms 2, 3 and the metro platform touch no walkway that reaches the others |
| Amsterdam Zuid (asdz) | 8 | 8 | 56/56 | `osm-routed` | 71 % estimated rise |
| Haarlem (hlm) | 8 | 8 | 56/56 | `osm-routed` | none |

## Method

### Platform matching (`build.match_platforms`)

1. An override (below) fixes the match of a platform.
2. A platform whose GTFS position is (0, 0) is unmapped ("GTFS gives no position").
3. **Rail** matches by `platform_code` against the OSM `ref` (or `local_ref`) of rail platforms
   and platforms of unknown mode within 300 m (`refs.match_quality`): an exact token (`14` in
   `13;14`) beats OSM sections of a whole GTFS platform (`5` → `5a`, `5b`; `1-2` → `1`, `2`),
   which beats a GTFS section of a whole OSM platform (`5a` → `5`). Then the `platform-far` gate.
4. **Metro** stops match among OSM metro platforms within 150 m: by ref when GTFS gives a code
   that an OSM ref names, else the nearest. Then the `platform-ambiguous` gate. The artefact
   notes say how each metro stop was matched.

OSM platform mode comes from `subway`/`light_rail` (metro), `train`, `tram` and `bus` tags;
`highway=platform` means bus only on a platform without `railway=platform`. A platform without
a mode tag takes the mode of the nearest track on its own plane within 30 m.

### Walking graph (`graph.py`)

Only mapped, legal pedestrian ways: footways, paths, corridors, pedestrian streets and areas,
steps, platforms, and streets where `foot`/`access` allow. Tracks are crossed only at
`railway=crossing` (pedestrians) or `railway=level_crossing` (a walkable road), or over tram
tracks; every such segment is a `crossing` flagged `level_crossing`. A walkway that meets a rail
track at any other node is cut there and listed by the survey. Areas are crossed in straight
lines that stay inside them. Lifts are `highway=elevator` nodes split into one port per level
(by `level`, else per way or area), with a lift ride between ports; a stair or escalator end
at a lift node on a platform area stands on that area, as any stair end does.

### PathFeatures

- **Access points** are the nodes where something leaves the platform (stairs, escalator, lift,
  walkway). `position_m` runs along the platform's main axis from its west (or south) end.
  Paths run access point → access point; the door → access point walk is
  `on_platform_default_m` (20 m; an override can set a measured value).
- **Rise of stairs**, best first: override → `step_count` × 0.17 m → level difference × 4.5 m →
  0.5 × mapped length (1–8 m). **Direction**: override → `incline` → levels at both ends
  (including non-walkable `indoor=corridor` levels) → layers/tunnel/bridge → unknown (the label
  says so; the time is then a guess between the up and down speed).
- **Escalators** exist only in their running direction; `conveying=yes` without `oneway`, or
  `reversible`, is usable both ways ("running direction unknown" in the label). Length is along
  the slope.
- **Same physical platform** (same OSM platform, or two faces of one island): one `platform`
  segment of max(10 m, GTFS stop distance), as the engine's heuristic does.
- **Lifts** only when no lift-free path exists; the notes list the lift-only pairs.
- **Candidates:** for each of the four default profiles, the fastest path; duplicates are
  removed, so a pair has one to four paths.

### Plausibility gates (`quality.py`, decision D29)

The gates are generic rules on geometry; they never look at a station's name. What a gate
rejects is left to the engine's heuristic (`geometry: heuristic`, risk unknown, R3) and recorded
as one note per item: `gate <rule>: <platforms>: <detail> [<GTFS stop ids>]`. The tables read
the notes back (`reason` and `gate_*` columns).

| Gate | Rejects | Threshold | Rejected now |
|---|---|---|---|
| `platform-far` | a rail platform's ref match | the GTFS stop lies more than **50 m** outside the OSM platform | 16 platforms, 11 stations |
| `platform-ambiguous` | the proximity matches of several metro stops on one OSM platform | an OSM metro platform matched to no stop is at most **15 m** farther from one of them | 16 platforms, 7 stations |
| `sanity` | every candidate path of a pair | longer than 800 m, more than 5 lift rides, or shorter than the straight line between its ends | 8 pairs, 4 stations |
| `detour` | every remaining candidate of a pair | longer than **3 × the straight line between its end points + 150 m** | 14 pairs, 7 stations |
| `slow` | a pair | the running profile's best path takes more than **120 s**, lift rides excluded | 22 pairs, 2 stations |

How the thresholds follow from the data (OSM of 2026-12-14, all targets built with the gates
off):

- **50 m (`platform-far`).** Of 983 rail ref matches the median distance is 0 m (the GTFS
  stop lies on its platform), the 95th percentile 10 m. Every match beyond 50 m puts the GTFS
  stop on or next to another platform: GTFS and OSM swap the section letters at Roosendaal
  (3a/3b, 4a/4b), Daarlerveen (1a/1b) and Amersfoort (5b), swap the platform numbers at
  Eygelshoven, and the stop lies on another numbered platform at Spaubeek, Rilland-Bath,
  Venray, Oldenzaal, Ede-Wageningen, Veenendaal-De Klomp and Zwolle 13. The matches between 30
  and 50 m (Assen 1, Leeuwarden 5, Almelo 2 and 4, Landgraaf 3) are GTFS stops placed beside or
  between platforms, with the right platform as the nearest of its ref.
- **15 m (`platform-ambiguous`).** Two metro stops (one per direction) that both land on one
  OSM platform are right on an island and wrong on side platforms, where the change runs over
  the tracks. Where an OSM platform that no stop is matched to lies at most 14 m farther than
  the shared one, OSM has side platforms with the tracks between them and GTFS cannot place the
  stops: Dijkzigt (stops at one coordinate, 14 m), Beurs (11 m), Amsterdam Centraal line 52
  (0–3 m), Rotterdam Alexander, Maashaven, Ambachtsland and Zalmplaat (0–2 m). Shared islands
  have the next platform at least 20 m farther (Amstelveenseweg 20–24 m, Amsterdam Centraal
  east–west line 97 m). Stops with a code are matched by ref first, which places them at side
  platforms with refs (Capelle Centrum, Hesseplaats, Kralingse Zoom, Nootdorp).
- **3 × + 150 m (`detour`).** Of 3,426 candidate paths, the 14 beyond this line are 265–497 m
  long for end points 11–17 m apart (Oss West, Romeynshof, Zaandam Kogerveld, Nieuw Verlaat,
  Leidschendam-Voorburg, Oosterbeek) or 433 m for 88 m (Voorburg 't Loo): walks out of the
  station and back, because OSM lacks the connection inside it. The longest kept
  detours are walks round a platform end (Santpoort Noord 192 m for 27 m, Veenendaal West 180 m
  for 22 m). The straight line is taken between the path's end points, not between the
  platforms, because platforms above one another are 0 m apart in the plane.
- **120 s (`slow`).** The running profile's best path takes a median 31 s (90th percentile
  82 s, 2,878 pairs). The longest changes of the largest stations take 103–109 s (Amsterdam Centraal metro ↔
  15, Amsterdam Sloterdijk, Rotterdam Centraal metro ↔ 15). Beyond 120 s are only Den Haag
  Centraal 1 ↔ 2–11 (130–152 s over a footbridge outside the station hall), Maarn (480 m along
  streets through a road tunnel) and the detours above.

Flagged but kept: lift-only pairs, level crossings, rises estimated from mapped length, and
stairs or escalators of unknown direction. The artefact notes count each per station with
examples; `transfer-times.csv` marks each pair (`flags`).

### Readable tables

`make stations` writes `data/stations/transfer-times.csv` (one row per ordered platform pair,
mapped or not) and `coverage.csv` (one row per station) from the artefacts
(`sprinter_data/osm/tables.py`). The walking seconds per default profile come from the
engine's own functions (`sprinter_engine.transfer.paths.path_times`, the engine's default
profiles and lift policy). `server/tests/test_station_artefacts.py` fails when the committed
tables differ from what the artefacts give, and checks the seconds against the engine's
`PathCatalog` on the fixture snapshot.

## How OSM maps Dutch stations

**Train platforms** are mostly areas (`railway=platform` + `public_transport=platform`, closed
way or multipolygon), one area per platform face, with `ref` = the track number. The two faces
of an island share an edge (Rotterdam "Spoor 6" + "Spoor 7"), and the builder groups touching
areas into one island, because the stairs are often glued to only one face. Combined refs
(`6;7`, `6/7`, `5a;5b`, `1-2`, "Spoor 14", "11 en 12") are parsed. **Sections** (`5a`, `5b`)
are separate areas with their own ref at some stations (Amsterdam Centraal, Amersfoort,
Roosendaal). GTFS has `5`, `5a` and `5b` as separate stops, so the whole-platform stop `5` maps
to all `5x` areas, and a GTFS section without an OSM section maps to the whole platform.

**Metro platforms** are areas or linear ways, often one per side; RET platforms often carry
`ref` = the GTFS platform code. GTFS metro positions are rough: Rotterdam Centraal's three
metro stops share one coordinate, Amsterdam Centraal's line-52 stops lie 36 and 74 m from the
platform.

**Pedestrian network:** stairs are `highway=steps` with `incline`, often `step_count`,
sometimes `level=a;b`. Escalators are `highway=steps` + `conveying` (`forward`, or the older
`conveying=yes` + `oneway=yes`). Lifts are `highway=elevator` nodes. Larger stations use
indoor tagging (`indoor=*`, `level=*`).

## OSM pitfalls and how the builder handles them

1. **Tunnel ways glued to platform outlines** (Rotterdam): footways with `tunnel=yes layer=-1`
   share nodes with the platform areas above them. A node attaches to an area only if every
   walkway through it is on the area's plane, so the tunnel is not taken for part of the
   platform.
2. **`layer` is a drawing order, not a height**: platforms carry `layer=1` while the paths on
   them have none (Schiedam, Amsterdam), or `layer=-1` with `level=0` under a viaduct
   (Amsterdam Sloterdijk 3–6). Two walkways are on different planes only with proof: two
   different `level`s, tunnel vs. not, bridge vs. not, or two different explicit layers. A
   negative layer counts as below ground only without a `level` of 0 or more.
3. **Untagged tram platforms over the metro tunnel** (Amsterdam Stationsplein): mode inference
   looks only at tracks on the platform's own plane, so these are not taken for metro platforms.
4. **Street stairs above an underground platform** (Amsterdam east–west metro): a stair's
   mid-flight nodes lie inside the metro platform outline. Only stair *ends* can stand on an
   area, and only if the stair's own tags fit the area's level.
5. **Stairs that end at a lift node** (Leiden Centraal, the stairs from the tunnel to the
   islands 4/5 and 8/9): the stair's end stands on the platform area like any stair end, so the
   stair, not a lift ride, connects the platform.
6. **`highway=platform` on railway platforms** (Abcoude): such a platform is a railway
   platform; its mode comes from the tracks.
7. **GTFS and OSM disagree on platform names**: swapped section letters (Roosendaal,
   Daarlerveen, Amersfoort 5b) or numbers (Eygelshoven). The `platform-far` gate leaves these
   platforms to the heuristic; an override can set the match once checked on site.
8. **Den Haag Centraal**: in this extract platform 1 reaches 2–11 only by a route outside the
   station hall over a footbridge (the `slow` gate rejects those 20 pairs); platform 12 and the
   RandstadRail platform reach 2–11 by the same route (81–114 s, kept, longer than the walk
   through the hall), and 24 pairs with platform 12 need a lift. Each train platform has a
   single access point: 2–11 in the middle, at stairs to a footbridge, 1 and 12 at one end. The
   20 m door → access point default underestimates the walk from a door far from it.
9. **Platforms that touch no walkway** (Nieuw Vennep, Uitgeest 3/4a/4b, Amsterdam Bijlmer
   ArenA 2, 3 and metro): their pairs have no OSM path (`no-path`).
10. **Rises are often estimated**: 904 routed pairs have a best path with a rise estimated
    from mapped length; the segment labels say so ("rise estimated from length").
11. **Ticket gates** (`barrier=gate|turnstile`, e.g. between NS and RET/GVB metro) are ordinary
    nodes in the walking graph and add no time to the path. The transfer model adds a fixed 10 s
    to every rail ↔ metro change for checking out and in (decision M7).
12. **Untagged footway/track intersections** are cut, never crossed, and listed by
    `make osm-survey`.
13. **Stations abroad** have GTFS positions of (0, 0) or lie outside the Netherlands extract;
    their platforms are unmapped.

## Overrides

`data/stations/overrides/<complex_id with ':' -> '_'>.yaml`, loaded with
`sprinter_contracts.yamlio` and validated strictly (an unknown key is an error). Every section
is optional. A path that uses an overridden way or link gets `geometry: osm+manual`. A platform
match set by an override is not subject to the platform gates.

```yaml
complex_id: "stoparea:17894"         # must match the file name
on_platform_default_m: 20            # measured door -> access point walk, if you have one
notes: ["why these overrides exist; they are copied into the artefact"]
platforms:                           # fix the GTFS <-> OSM platform mapping
  - gtfs: "14"                       # platform code, or GTFS platform_id (metro)
    osm: [way/34638705]              # OSM platform(s); replaces the automatic match
  - gtfs: "4271684"
    unmapped: true                   # leave it to the engine's heuristic
exclude: [way/1560889203]            # wrongly tagged elements to ignore
ways:                                # corrections to one OSM way
  - osm: way/469218173
    rise_m: 4.8                      # measured rise (magnitude)
    incline: up                      # up | down, relative to the way's node order
    conveying: forward               # forward | backward | reversible | no
    length_m: 22                     # measured walking length (replaces the geometry)
    safety_flags: [crowded]          # crowded | narrow_platform | level_crossing
links:                               # connections OSM is missing (both ways unless one_way)
  - from: node/4635994663
    to: node/4635994664
    kind: stairs                     # walk | platform | stairs | escalator | lift | crossing
    rise_m: -5.1                     # signed, + is up from `from` to `to`
    length_m: 10                     # default: straight-line distance
    one_way: false
    label: "stairs to the tunnel"
```

`data/stations/overrides/` holds no override files. An override records what someone checked
at the station, not a guess from the map.

## Golden case: Rotterdam Centraal 6 → 14 (`data/golden/sch-utr-via-rt.yaml`)

The artefact holds a single path for this pair, so all four profiles use it. It takes the
stairs, which agrees with the case's note that the stairs are faster than the escalator:

| Segment | Length | Rise |
|---|---|---|
| stairs down from platform 6 (30 steps, `step_count`) | 10.4 m | −5.1 m |
| passenger tunnel (footways + pedestrian areas, `layer=-1`) | 77.3 m | 0 |
| stairs up to platform 14 (30 steps) | 10.4 m | +5.1 m |

`horizontal_m` 77.3, stairs 5.1 m up and 5.1 m down, no escalator, no lift, no safety flags,
geometry `osm`. Its row in `transfer-times.csv` gives walking times of 112.2 / 80.0 / 48.2 /
35.7 s (relaxed / brisk / running / sprint).

The change has 120 s (08:03 → 08:05). With the default profiles (decision M1), which do not
respect the whistle (decision M11), there is no door lead; gates and calibration are 0:

| Profile | pathTime | t_needed = alight + onPlatform + path + reserve | slack in 120 s | slack with the whistle respected (+20 s) |
|---|---|---|---|---|
| relaxed | 96.9 s | 20 + 15.4 + 96.9 + 10 = 142.2 s | −22 s | −42 s |
| brisk | 68.8 s | 12 + 11.1 + 68.8 + 5 = 97.0 s | +23 s | +3 s |
| **running** | **41.9 s** | 8 + 6.3 + 41.9 + 3 = **59.2 s** | **+61 s** | +41 s |
| sprint | 31.3 s | 5 + 4.4 + 31.3 + 0 = 40.7 s | +79 s | +59 s |

The case records outcome `just` with 10 s to spare for the running profile, so the running
estimate is 30–50 s more optimistic than the observation. The case's notes place the traveller
halfway along the front coach; the 20 m door → access point default does not represent that
walk, and crowding in the tunnel is not modelled. CLAUDE.md rule 5 applies: the transfer model
is not widened to make the case match.

## Licence

OSM data is © OpenStreetMap contributors, ODbL 1.0. The artefacts and the two tables are a
derived database: each artefact carries the attribution in its `notes`, and they are
share-alike if published (`docs/data-sources.md` §7).
