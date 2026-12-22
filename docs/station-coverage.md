# Station coverage in OpenStreetMap

How the station builder (`server/src/sprinter_data/osm/`) turns OpenStreetMap into one station
map (`StationArtefact`) per complex in `data/stations/`, what it checks, and what the current
maps cover. The contract and the path semantics are in `docs/transfer-model.md` ("PathFeatures
semantics"); the column meanings of the three tables are in `data/stations/README.md`.

- **Targets:** every complex with two or more platforms of which at least one is a train, metro
  or tram platform (complex = interchange, decisions D11, D31 and D32), with all its platforms,
  bus stops included: 1,102 complexes with 4,914 platforms (1,245 rail, 238 metro, 1,257 tram,
  2,174 bus). Complexes with one platform have no pair to map, and bus-only complexes use the
  engine's street heuristic. The targets file `data/fixtures/station-targets/targets.csv` (one
  row per platform) lists them; `make station-targets` writes it, with `provenance.json`, from a
  snapshot of the full GTFS-NL feed of the frozen fixtures (`NL-20261211.gtfs.zip`, its sha256
  in the provenance) on their service dates, 14 and 15 December 2026, because no committed
  fixture holds the bus stops of every station. `targets.read_targets` reads it; `--stations`
  picks a subset by IFF code or complex id, and `--fixture` takes the targets from a frozen
  fixture's snapshot instead. Its train, metro and tram platforms are those of fixture
  `tt2027_20261214_tram` (a test checks this against `tt2027_20261214_bus`). Complexes without a
  train station have no IFF code and are named by complex id (`stoparea:617455`). The engine
  looks maps up by complex id and platform id, so a timetable without buses or trams uses the
  same maps and ignores the platforms and complexes it does not have.
- **Bus stops** in a map: a pair of two bus stops is not routed (`quality.routes_pair`; the
  engine's street heuristic estimates that change), and a pair with a bus stop keeps only its own
  candidate paths, without the paths per access group (`quality.group_paths_for`, below). The
  tables leave out the pairs of two bus stops.
- **Source:** one Geofabrik `netherlands-latest.osm.pbf` for every map: replication timestamp
  **2026-12-14T21:21:21Z**, 1,416,803,195 bytes, sha256 `8b9c2d38…75740` (every artefact
  records `osm_timestamp` and `source_sha256`; `docs/data-sources.md` §7 has the full hash).
- **Clip:** everything within 400 m of the complex centre or of any of its GTFS train, metro
  and tram platforms whose position GTFS gives (`extract.ClipTarget.for_complex`). Bus stops are
  no clip anchor, so a complex has the same clip with or without its bus stops, and its train,
  metro and tram platforms and pairs come out the same as in a build without buses (stop boards
  depend on the tracks a clip holds). Bus stops lie a median 53 m from the nearest anchor; 24
  of 2,174 lie more than 200 m from one, near the clip's edge. GTFS-NL gives (0, 0) for stops it
  has no position for (84 platforms of stations abroad); those are no clip anchor and are left
  unmapped.
- **Regenerate:** `make osm-download` (once; an interrupted transfer resumes), then
  `make stations` (every target, then the tables) or `make station STATION=rtd` (one
  station by IFF code or complex id, then the tables from all artefacts). `OSM_PBF=file` and
  `OSM_CLIPS=dir` (absolute paths) read the extract from, and keep the clips in, another place.
  Clipping all targets takes about five minutes and up to about 2.5 GiB of memory; building
  them took 168 s with 5 worker processes (`--jobs`; the default is 8). A full build removes the
  artefacts of complexes that are no longer targets. `make osm-survey` (optionally
  `STATION=rtd,ut`) prints the per-station survey as Markdown: platform mapping, network
  counts, gate rejections, flags and gaps. `make station-targets` (needs the downloaded feed,
  `data/fixtures/timetables/README.md`) writes the targets file again.

## Nationwide summary

Counts from `data/stations/coverage.csv`, `transfer-times.csv` and `stop-boards.csv` (OSM of
2026-12-14):

- **`osm-routed`:** every platform is mapped and every ordered pair the map routes (every pair
  but two bus stops) has a path.
- **`osm-partial`:** some pairs have paths.
- **`heuristic`:** no pair has a path.

| Platforms of the complex | `osm-routed` | `osm-partial` | `heuristic` | total |
|---|---|---|---|---|
| rail only | 31 | 2 | 102 | 135 |
| metro only | 16 | 0 | 13 | 29 |
| tram only | 261 | 4 | 79 | 344 |
| rail + bus | 96 | 172 | 41 | 309 |
| metro + bus | 4 | 23 | 11 | 38 |
| tram + bus | 40 | 103 | 47 | 190 |
| metro + tram | 5 | 8 | 1 | 14 |
| rail + metro + bus | 2 | 3 | 0 | 5 |
| rail + tram + bus | 3 | 11 | 0 | 14 |
| metro + tram + bus | 0 | 13 | 0 | 13 |
| rail + metro + tram + bus | 1 | 10 | 0 | 11 |
| total | 459 | 349 | 294 | 1,102 |

The rail-only `heuristic` complexes include the stations abroad (Germany, Belgium) that Dutch
trains serve: the Netherlands extract holds no data for them. Every train, metro and tram
platform and every pair between them is the same as in a build without buses; 41 complexes are
targets only through their bus stops (one train platform and bus stops: Kampen, Bedum, Harlingen
Haven).

- **Platforms:** 3,904 of 4,914 GTFS platforms are matched to an OSM platform: 998 of 1,245
  rail, 183 of 238 metro, 1,162 of 1,257 tram and 1,561 of 2,174 bus platforms.
- **Pairs:** the maps route 25,410 ordered platform pairs: 7,954 without a bus stop and 17,456
  between a bus stop and a train, metro or tram platform (the 9,126 pairs of two bus stops are
  not routed). 16,182 have OSM paths (geometry `osm`): 6,032 without a bus stop, 10,150 with
  one. The other 9,228 use the engine's heuristic. By reason (`reason` column): 3,518 involve an
  unmapped platform (2,846 of them with a bus stop), 4,018 have no OSM path between mapped
  platforms (3,262 with a bus stop), and 1,692 were rejected by a gate (below).
- **Walking time** (running profile, `onPlatform + pathTime`, pairs that need no lift): median
  47.6 s, 90th percentile 92.2 s (15,728 pairs); with a bus stop median 54.0 s, 90th percentile
  91.1 s, at most 191 s (9,906 pairs).
- **Flags** on the running profile's best path of the routed pairs (kept): a rise estimated
  from mapped length in 3,146 pairs at 89 stations; a stair or escalator of unknown direction
  in 1,042 pairs at 32 stations; only a lift connects 454 pairs at 15 stations (risk unknown,
  decision M4); a level crossing over train tracks in 952 pairs at 148 stations (legal; flagged,
  and a change over it has an unknown chance, M21); tram tracks crossed in 2,030 pairs at 373
  stations (legal, flagged, M5; crossing a street with tram tracks between the two stops of a
  tram stop counts); 4 pairs cross both.
- **Paths per routed pair:** 12,919 of the 16,182 have one path, 2,829 two to four, 434 five to
  eleven (the pair's own candidates, then the paths per access group, below). A pair with a
  bus stop has its own candidates only: 9,318 of the 10,150 have one path, the others two or
  three.
- **Stop boards** (below): 2,013 boards on 543 of the 1,245 GTFS rail platforms (998 of them
  matched to an OSM platform), at 256 stations; 181 stations have four or more. 378 boards are
  matched by track ref, 1,635 as the board of the single track beside their platform.

The complexes with nine or more train, metro and tram platforms (all rows:
`data/stations/coverage.csv`). The columns up to "Pairs routed" and the last column count the
train, metro and tram platforms only; "Bus stops" gives the complex's bus stops (mapped) and
the pairs between a bus stop and another platform that have paths; "Coverage" is the complex's,
bus stops included.

| Station | Platforms | Mapped | Pairs routed | Bus stops (mapped), pairs routed | Coverage | Stop boards (platforms) | What rests on estimates or was rejected |
|---|---|---|---|---|---|---|---|
| Amsterdam Centraal (asd) | 30 | 28 | 702/870 | 12 (12), 648/720 | `osm-partial` | 4 (1) | metro line 52: `platform-ambiguous` (2 stops, two side platforms); 54 pairs without an OSM path; 64 % of best paths have an estimated rise |
| Utrecht Centraal (ut) | 22 | 22 | 462/462 | 35 (35), 1,540/1,540 | `osm-routed` | 80 (11) | none |
| Den Haag Centraal (gvc) | 21 | 21 | 400/420 | 14 (10), 420/588 | `osm-partial` | 0 | 1 ↔ 2–11: `slow` (20 pairs, an outside route); lift only (40 pairs); 91 % estimated rise |
| Rotterdam Centraal (rtd) | 20 | 20 | 380/380 | 6 (6), 240/240 | `osm-routed` | 39 (11) | metro escalators: direction unknown (78 pairs); 29 % estimated rise |
| Den Haag HS (gv) | 15 | 15 | 110/210 | 3 (0), 0/90 | `osm-partial` | 13 (5) | 100 pairs without an OSM path; lift only (36 pairs) |
| Zwolle (zl) | 15 | 13 | 156/210 | 23 (23), 598/690 | `osm-partial` | 7 (5) | 13: `platform-far` (83 m); 4: no OSM platform with that ref |
| Amsterdam Sloterdijk (ass) | 13 | 13 | 156/156 | 13 (8), 26/338 | `osm-partial` | 40 (10) | direction unknown (6 pairs); 17 % estimated rise |
| Amsterdam Zuid (asdz) | 13 | 10 | 90/156 | 10 (7), 140/260 | `osm-partial` | 17 (4) | tram stops: `platform-ambiguous` (3 stops); 80 % estimated rise |
| 's-Hertogenbosch (ht) | 11 | 11 | 110/110 | 10 (10), 220/220 | `osm-routed` | 64 (11) | none |
| Arnhem Centraal (ah) | 10 | 10 | 90/90 | 19 (19), 140/380 | `osm-partial` | 54 (9) | none |
| Den Haag Laan v NOI (laa) | 10 | 10 | 58/90 | 2 (2), 32/40 | `osm-partial` | 10 (3) | 32 pairs without an OSM path; lift only (42 pairs); direction unknown (14 pairs); 24 % estimated rise |
| Dordrecht (ddr) | 10 | 10 | 90/90 | 6 (6), 120/120 | `osm-routed` | 7 (3) | 18 % estimated rise |
| Leiden Centraal (ledn) | 10 | 10 | 90/90 | 17 (17), 40/340 | `osm-partial` | 19 (6) | none |
| Amsterdam Muiderpoort (asdm) | 9 | 9 | 8/72 | 2 (2), 8/36 | `osm-partial` | 11 (3) | 64 pairs without an OSM path |
| Schiedam Centrum (sdm) | 9 | 9 | 72/72 | 6 (0), 0/108 | `osm-partial` | 4 (1) | direction unknown (48 pairs); 67 % estimated rise |

## Method

### Platform matching (`build.match_platforms`)

1. An override (below) fixes the match of a platform.
2. A platform whose GTFS position is (0, 0) is unmapped ("GTFS gives no position").
3. **Rail** matches by `platform_code` against the OSM `ref` (or `local_ref`) of rail platforms
   and platforms of unknown mode within 300 m (`refs.match_quality`): an exact token (`14` in
   `13;14`) beats OSM sections of a whole GTFS platform (`5` → `5a`, `5b`; `1-2` → `1`, `2`),
   which beats a GTFS section of a whole OSM platform (`5a` → `5`). Then the `platform-far` gate.
4. **Every other stop** (metro, tram and bus stops, which mostly have no platform code) matches
   among the OSM platforms within 150 m whose modes include its own: by ref when GTFS gives a
   code that an OSM ref names, else the nearest. Then the `platform-ambiguous` gate. The
   artefact notes say how each stop without a code was matched.

OSM platform mode comes from `subway`/`light_rail` (metro), `train`, `tram` and `bus` tags;
`highway=platform` means bus only on a platform without `railway=platform`. A platform without
a mode tag takes the mode of the nearest track on its own plane within 30 m. A platform also has
the set of modes whose stops may lie at it (`graph.platform_modes`): every mode its tags name,
where `light_rail` names both metro and tram, or, without a mode tag, the modes of that nearest
track (a light-rail track: metro and tram). GTFS-NL runs Utrecht's sneltram and RandstadRail
lines 3 and 4 as tram, while OSM tags their platforms `light_rail=yes` (Utrecht Centraal,
Nieuwegein, Zoetermeer) or `subway=yes` + `tram=yes` (Leidschenveen).

### Walking graph (`graph.py`)

Only mapped, legal pedestrian ways: footways, paths, corridors, pedestrian streets and areas,
steps, platforms, and streets where `foot`/`access` allow. Tracks are crossed only at
`railway=crossing` (pedestrians) or `railway=level_crossing` (a walkable road), or over tram
tracks. Every such segment is a `crossing`, flagged by what it crosses (decision M21):
`level_crossing` at a node of a train track (`railway=rail`, `light_rail`, `subway`,
`narrow_gauge` or `monorail`), at a node of a tram track only that is mapped with barriers
(`crossing:barrier` `yes`, `full`, `half` or `double_half`), or at a node tagged
`railway=crossing` or `level_crossing` on no tram track (with no mapped track at all, the tag
counts as train tracks); `tram_tracks` at any other node of a `railway=tram` track only. A
segment with nodes of both kinds carries both flags. A walkway that meets a train track at any
other node is cut there and listed by the survey. Areas are crossed in straight lines that stay
inside them. A walk edge (of a way, or a straight line across an area) that crosses a track
segment without a shared node gets the same flag as at a node (`level_crossing` for a train
track, `tram_tracks` for a tram track) and keeps its kind, label and length, but only when
both are at grade on one plane: neither is a tunnel, underground, below ground or a bridge, and
their `layer` and `level` are equal (missing counts as 0; a walk on several levels is not at
grade). Touching a track at an edge's end does not count. Lifts are `highway=elevator` nodes split into one port per level
(by `level`, else per way or area), with a lift ride between ports; a stair or escalator end
at a lift node on a platform area stands on that area, as any stair end does.

### PathFeatures

- **Positions along a platform** (access points, stop boards, where a path leaves or reaches
  it) are distances along the principal axis of the platform's matched OSM platforms, from
  where their outline starts along it (`geo.PlatformAxis`). `axis_start` and `axis_end` give
  the axis' ends (position 0 and `length_m`) as coordinates. `[0, length_m]` is the extent of
  those OSM platforms, where the platform's trains stand. A point beyond either end has a
  position below 0 or above `length_m`; nothing is clamped.
- **The platform's nodes** (`build.platform_nodes`) are the graph nodes on its own OSM
  platforms, and those on the other areas of its island from which the straight line to its own
  OSM platforms crosses no track on their plane. An island is every platform area that shares
  outline nodes with another, so it can hold areas beyond the platform's ends (the other
  section, the head of a terminus beyond the buffer stops) and, through such an area, another
  platform across the tracks: at Utrecht Centraal a head area beyond the buffer stops of tracks
  1–3 touches islands 1/2 and 3/4. The nodes on island 3/4 are not platform 1's; the stairs on
  the head area, 25–84 m beyond the end of track 1, are (positions 264.0–322.8 m on a 238.9 m
  platform). Paths start and end only at the platform's nodes.
- **Access points** are the platform's nodes where an edge leaves or reaches it, or that a
  stair, escalator or lift edge touches. `kind` says how: `escalator`, `stairs` or `lift` when
  such an edge touches the node (in that order), else `walk`. The top of an up escalator is an
  access point too, although its edge only arrives there. Of the 3,538 access points, 228 lie
  beyond their platform's end and 208 before its start.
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
- **Candidates:** first the pair's own: for each of the four default profiles, the fastest
  path from any access point of A; duplicates are removed, so there are one to four. Each
  default profile's best path is always one of these, so `transfer-times.csv` and every
  search with a default profile do not depend on what follows.
- **Paths per access group** follow (`build._group_paths`, decision D30). Access points within
  15 m of each other along A form a group; from each group (when A has two or more), the
  fastest path of each default profile that leaves A there and never re-enters A. Such a path
  is left out when it repeats one already there, fails the sanity or detour check, is slower
  than the pair's best by more than 120 s for every default profile, would be faster than the
  pair's best for a default profile (possible only through rounding), or is never faster from
  any door: another kept path plus the walk along both platforms between their ends is no
  slower for every default profile (`build._dominates`). A path needs a lift ride only when
  the pair's own candidates do.
- **`from_position_m` / `to_position_m`:** where each path leaves A (always one of A's access
  points) and reaches B, along their axes; null for same-platform paths.

### Plausibility gates (`quality.py`, decision D29)

The gates are generic rules on geometry; they never look at a station's name. What a gate
rejects is left to the engine's heuristic (`geometry: heuristic`, risk unknown, R3) and recorded
as one note per item: `gate <rule>: <platforms>: <detail> [<GTFS stop ids>]`. The tables read
the notes back (`reason` and `gate_*` columns).

| Gate | Rejects | Threshold | Rejected now |
|---|---|---|---|
| `platform-far` | a rail platform's ref match | the GTFS stop lies more than **50 m** outside the OSM platform | 16 platforms, 11 stations |
| `platform-ambiguous` | the proximity matches of several stops on one OSM platform | an OSM platform of their mode matched to no stop is at most **15 m** farther from one of them; bus stops and the other stops are gated apart | 146 platforms (81 bus stops), 53 stations |
| `sanity` | every candidate path of a pair | longer than 800 m, more than 5 lift rides, or shorter than the straight line between its ends | 22 pairs (6 with a bus stop), 7 stations |
| `detour` | every remaining candidate of a pair | longer than **3 × the straight line between its end points + 150 m** | 46 pairs (16 with a bus stop), 11 stations |
| `slow` | a pair | the running profile's best path takes more than **120 s**, or **240 s** when either platform is a tram or bus stop, lift rides excluded | 22 pairs, 2 stations |

How the thresholds follow from the data (OSM of 2026-12-14, the complexes with train or metro
platforms built with the gates off):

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
  15, Amsterdam Sloterdijk, Rotterdam Centraal metro ↔ 15). Of the pairs without a tram stop,
  beyond 120 s are only Den Haag Centraal 1 ↔ 2–11 (130–152 s over a footbridge outside the station hall), Maarn (480 m along
  streets through a road tunnel) and the detours above.
- **240 s (`slow`, when either platform is a tram or bus stop).** Tram stops join a station up
  to 320 m from it (decision D31), bus stops up to 400 m (decision D32), outside the station
  building. The running profile's best path between tram stops and the station's platforms
  takes up to 229 s: Rotterdam Noord ↔ Kootsekade, 308 m from the station, 197–229 s; Den Haag
  Centraal, Utrecht Centraal (between the tram stops on either side of the station, too),
  Amsterdam Zuid, Den Haag Mariahoeve, Den Haag HS and Amsterdam Centraal, 120–167 s: 280
  pairs. With a bus stop, 220 pairs take more than 120 s: 92 with a train platform (121–163 s:
  Amsterdam Zuid, Den Haag Centraal, Nijmegen Lent, Utrecht Centraal, Utrecht Leidsche Rijn,
  Wolvega), 96 with a metro platform (121–151 s: Amsterdam Centraal, Amsterdam Zuid) and 32
  with a tram stop (up to 185 s). A 120 s limit leaves such pairs to the engine's heuristic,
  which is shorter than these walks (`GATE_RUNNING_STREET_S` in `quality.py`). No pair with a
  tram or bus stop takes longer than 240 s.

On tram stops the other gates reject:

- **`platform-ambiguous`:** 49 tram stops at 24 complexes, where GTFS places the stops of both
  directions nearest to one OSM platform and the platform across the street, matched to no
  stop, lies at most 15 m farther.
- **`detour`:** 16 pairs with a tram stop at Leidschendam-Voorburg, Voorburg 't Loo, Zwarte Pad
  and Leidsewallen.
- **`sanity`:** 8 pairs between tram stops at De Savornin Lohmanplein, Seghwaert and Dorp.

Flagged but kept: lift-only pairs, level crossings over train tracks, walks over tram tracks,
rises estimated from mapped length, and stairs or escalators of unknown direction. The artefact notes count each per station with
examples; `transfer-times.csv` marks each pair (`flags`).

### Stop boards (`boards.py`, decision D30)

NS stop boards are OSM nodes `railway=signal` + `railway:signal:stop=NL:304` on a
`railway=rail` way, with `railway:signal:stop:carriages` (the coach counts: `6`, or `4;6`) and
`railway:signal:direction` (`forward` / `backward` along the way's node order, or both). A
train of N coaches stops with its front at the board for the smallest coach count of at least
N among the boards for its direction of travel, or at the largest when none is large enough;
the engine applies that rule, the station map records the boards per GTFS rail platform
(`StationPlatform.stop_boards`: position along the platform's axis, coach counts, `increasing`
or `decreasing` direction along the axis, track ref).

- **Tracks.** Track ways joined end to end, at a node where no other track way starts, ends or
  passes, form one track. A way's ref is its own `railway:track_ref`; a way without one takes
  the track's ref when the track's ways name exactly one value (Utrecht Centraal tags track 7
  only on its middle ways). A board on a way without a ref on a track whose ways name several
  values (`14` and the open-line number `214`) is not used.
- **Tracks beside a platform.** Every 5 m along the platform's axis, a line across it meets the
  platform's own OSM platforms and, on each side within 15 m of their edge, either a track or
  another area of the same island. A track is beside the platform when it is the nearest thing on its
  side on at least a quarter of those lines. An island drawn as one area per face (Rotterdam
  "Spoor 6" + "Spoor 7") so has one track beside each face; an island drawn as one area has a
  track on each side.
- **Matching.** A platform gets the boards whose way's ref is its GTFS code (`4a`), else those
  whose way's ref is the code's number (`5` for `5a`). It also gets the boards on ways without
  a ref when it has tracks beside it on one side only, the board's track is one of them, and no
  platform with another track number has that track beside it.
- **Dropped:** a board more than 15 m sideways from the platform's outline or more than 30 m
  beyond its ends; a coach count that is missing or not a whole number 1–20 (at most eight per
  board); a missing or unknown direction; a board on ways of different tracks or on ways that
  run against each other; a board whose way runs more than 45° off the platform's axis.
- **Consistency.** Along the direction of travel, each board's coach counts must exceed the
  previous board's (a longer train stops further on). When the boards of a platform and
  direction contradict this, the platform has no boards for that direction (a direction tagged
  the wrong way round, or boards of another section).

Coverage (OSM of 2026-12-14): the 1,102 clips hold 3,418 distinct `NL:304` nodes; 2,629 have
a coach count and 2,537 are valid boards. `stop-boards.csv` has 2,013 rows, 378 by track ref
and 1,635 as the board of the single track beside the platform. The stations that are targets
only through their bus stops add 31 of them; the clips of the other stations do not depend on
bus stops, so their boards are those of a build without buses. The valid boards that no
platform gets lie beside islands drawn as one area or
between two platforms, on ways whose ref names another track (`214`, `603a`, or tracks `1`, `2`,
`5` and `6` at Schiphol Airport, whose GTFS platforms are `1-2` and `5-6`), or in a direction
whose boards contradict each other.

| Station | Boards | Platforms with boards | By track ref |
|---|---|---|---|
| Utrecht Centraal (ut) | 80 | 11 of 16 | 80 |
| 's-Hertogenbosch (ht) | 64 | 11 of 11 | 0 |
| Arnhem Centraal (ah) | 54 | 9 of 10 | 0 |
| Rotterdam Centraal (rtd) | 39 | 11 of 16 | 37 |
| Leiden Centraal (ledn) | 19 | 6 of 10 | 9 |
| Zwolle (zl) | 7 | 5 of 15 | 7 |
| Amsterdam Centraal (asd) | 4 | 1 of 27 | 4 |
| Den Haag Centraal (gvc) | 0 | 0 of 13 | 0 |

Utrecht Centraal platform 7 has the boards 12, 10, 8, 6, 4 at 32.8–162.9 m (`decreasing`)
and 4, 6, 8, 12, 14 at 284.7–394.2 m (`increasing`), on track 7. The front of a train on track
7 whose position NS published (Virtual Train, 2026-12-15) lay within 1 m of the board for its
coach count. Of the 553 platform
directions with two or more boards, all order their coach counts along the direction of travel
(the consistency rule keeps only those).

### Readable tables

`make stations` writes `data/stations/transfer-times.csv` (one row per ordered platform pair,
mapped or not), `coverage.csv` (one row per station) and `stop-boards.csv` (one row per stop
board) from the artefacts (`sprinter_data/osm/tables.py`). The walking seconds per default profile come from the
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

**Tram platforms** are areas or linear ways, usually one per direction on either side of the
street, tagged `tram=yes` or without a mode tag beside a tram track. Sneltram and RandstadRail
platforms are tagged as light rail (above, "Platform matching"). Platforms that trams share with
buses are often tagged as bus platforms only (`highway=platform` without `railway=platform` or
`tram=yes`: Amsterdam Mercatorplein and Keizersgracht, Zoetermeer Hoekenes). Of the 1,257 GTFS
tram stops of the targets, 1,162 are matched; 46 have no OSM platform of their mode within
150 m, and 49 are left out by the `platform-ambiguous` gate.

**Bus platforms** at stations are mapped as areas or ways (`highway=platform` with `bus=yes`, or
`public_transport=platform` without a rail tag), one per stop or one area for a whole bus
station (Zwolle), or only as a node beside the road (`highway=bus_stop`). Bus stops match by
mode and proximity like tram stops (by ref when GTFS gives a code that an OSM ref names, else
the nearest bus platform within 150 m). Of the 2,174 GTFS bus stops of the targets, 1,561 are
matched; 532 have no OSM bus platform that is a way or an area within 150 m, and 81 are left out
by the `platform-ambiguous` gate, which compares bus stops only with bus stops.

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
   through the hall), and 40 pairs with platform 12 need a lift (24 with the train and
   RandstadRail platforms, 16 with the tram stops). Each train platform has a single access
   point: 2–11 in the middle, at stairs to a footbridge, 1 and 12 at one end. The 20 m door →
   access point default underestimates the walk from a door far from it.
9. **Platforms that touch no walkway** (Nieuw Vennep, Uitgeest 3/4a/4b, Amsterdam Bijlmer
   ArenA 2, 3 and metro): their pairs have no OSM path (`no-path`).
10. **Rises are often estimated**: 1,192 routed pairs have a best path with a rise estimated
    from mapped length; the segment labels say so ("rise estimated from length").
11. **Ticket gates** (`barrier=gate|turnstile`, e.g. between NS and RET/GVB metro) are ordinary
    nodes in the walking graph and add no time to the path. The transfer model adds a fixed 10 s
    for checking out and in to every rail ↔ metro change (decision M7) and every change between
    tram and rail or metro (decision M16).
12. **Untagged footway/track intersections** are cut, never crossed, and listed by
    `make osm-survey`.
13. **Stations abroad** have GTFS positions of (0, 0) or lie outside the Netherlands extract;
    their platforms are unmapped.
14. **Light rail is metro and tram**: OSM tags the platforms of Utrecht's sneltram and of
    RandstadRail `light_rail=yes`, or `subway=yes` + `tram=yes`, while GTFS-NL runs those lines
    as tram (and RandstadRail E as metro). A platform's mode set (`graph.platform_modes`) holds
    both, so tram and metro stops match these platforms.
15. **Tram and bus stops apart from the station**: tram stops that join a station complex lie
    up to 308 m from its stop area (decision D31), bus stops up to 342 m (decision D32), outside
    the station building. The walk to them takes the running profile up to 229 s, so the
    `slow` gate allows 240 s for a pair with a tram or bus stop (above).
16. **Bus stops mapped as nodes**: many Dutch bus stops are mapped only as a node
    (`highway=bus_stop`, `public_transport=platform`) beside the road. The builder matches
    platforms that are ways or areas, so such a stop is unmapped ("no OSM bus platform within
    150 m") and its pairs use the engine's heuristic. Of the 613 unmapped bus stops of the
    targets, 563 have such a node within 30 m.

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
  - gtfs: "14"                       # platform code, or GTFS platform_id (metro, tram)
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
    safety_flags: [crowded]          # crowded | narrow_platform | level_crossing | tram_tracks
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

The pair's own candidates are a single path, so all four profiles use it; three paths per
access group of platform 6 follow it (from the stairs at 122.9 m and the escalators at
216.9 m). It takes the stairs at 271.1 m, which agrees with the case's note that the stairs
are faster than the escalator:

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

OSM data is © OpenStreetMap contributors, ODbL 1.0. The artefacts and the three tables are a
derived database: each artefact carries the attribution in its `notes`, and they are
share-alike if published (`docs/data-sources.md` §7).
