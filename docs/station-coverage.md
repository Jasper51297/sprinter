# Station coverage in OpenStreetMap

What OSM gives the station builder (`server/src/sprinter_data/osm/`) for the Phase 3 target
complexes, and what it cannot give. The builder turns it into one `StationArtefact` per complex
in `data/stations/` (contract: `docs/transfer-model.md`, "PathFeatures semantics").

- **Source:** Geofabrik `netherlands-latest.osm.pbf`, replication timestamp
  **2026-12-10T21:21:06Z**, 1,416,234,585 bytes, sha256 `1510405c…2a104970` [feed 2026-12-11].
- **Clip:** everything within 400 m of the complex centre or any of its GTFS platforms.
- **Platforms:** from the snapshot of fixture `tt2027_20261214` (complex = interchange, D11).
- **Regenerate:** `make osm-download` (once), `make stations` or `make station STATION=rtd`,
  `make osm-survey` (the per-station tables below, as Markdown).

## Verdict

| Station | Complex | GTFS platforms | Mapped | Pairs routed | Coverage | Caveats |
|---|---|---|---|---|---|---|
| Utrecht Centraal (ut) | `stoparea:17843` | 16 rail | 16 | 240/240 | `osm-routed` | none significant; best-mapped station |
| Amsterdam Centraal (asd) | `stoparea:18188` | 23 rail + 4 metro | 27 | 702/702 | `osm-routed` | many stair rises estimated; line 52 matched at 36/74 m |
| Amsterdam Zuid (asdz) | `stoparea:18146` | 4 rail + 4 metro | 8 | 56/56 | `osm-routed` | stair rises estimated (no step_count) |
| Rotterdam Centraal (rtd) | `stoparea:17894` | 13 rail + 3 metro | 16 | 240/240 | `osm-routed` | metro escalators: direction and rise unknown |
| Den Haag Centraal (gvc) | `stoparea:18217` | 12 rail + 1 metro | 13 | 156/156 | `osm-routed` | **platform 12 only by lift** (24 pairs, risk unknown) |
| Amersfoort Centraal (amf) | `stoparea:345453` | 8 rail | 8 | 56/56 | `osm-routed` | none significant |
| Schiedam Centrum (sdm) | `stoparea:17964` | 4 rail + 3 metro | 7 | 42/42 | `osm-routed` | metro escalators: direction and rise unknown |

`osm-routed` means every GTFS platform maps to an OSM platform and every ordered pair has a
path; it does not mean every number is measured. What is estimated is listed per station and
named in each segment label ("rise estimated from length", "direction unknown").

Running-profile `pathTime` of the best path per pair (not `t_needed`):

| Station | median | max | best path uses an estimated rise | … a stair of unknown direction | lift-only pairs |
|---|---|---|---|---|---|
| Utrecht Centraal | 32 s | 61 s | 0 / 240 | 0 | 0 |
| Amsterdam Centraal | 37 s | 109 s | 480 / 702 | 28 | 0 |
| Amsterdam Zuid | 41 s | 53 s | 40 / 56 | 0 | 0 |
| Rotterdam Centraal | 43 s | 103 s | 102 / 240 | 78 | 0 |
| Den Haag Centraal | 46 s | 193 s | 144 / 156 | 0 | 24 |
| Amersfoort Centraal | 26 s | 73 s | 0 / 56 | 0 | 0 |
| Schiedam Centrum | 27 s | 43 s | 32 / 42 | 32 | 0 |

## How OSM maps Dutch stations (what the builder relies on)

**Train platforms** are areas (`railway=platform` + `public_transport=platform`, closed way or
multipolygon), one area **per platform face**, with `ref` = the track number. In these seven
stations no train platform uses a combined ref like `6;7` or `18;19`: the two faces of an
island are two areas that share an edge (Rotterdam "Spoor 6" + "Spoor 7", Utrecht 18 + 19). The
builder groups touching areas into one island, because the stairs are often glued to only one
face (Utrecht 18 and Amersfoort 5b have none of their own). Combined refs are still parsed
(`6;7`, `6/7`, `5a;5b`, `1-2`, "Spoor 14", "11 en 12") for other stations.

**Sections** (`5a`, `5b`) are separate areas with their own ref at Amsterdam Centraal (2a/2b …
15a/15b) and Amersfoort (4a/4b, 5a/5b). GTFS has `5`, `5a` and `5b` as separate stops, so the
whole-platform stop `5` maps to all `5x` areas, and a GTFS section with no OSM section maps to
the whole platform. Amsterdam 15b is three features (a multipolygon and two ways); Utrecht 4
is two.

**Metro platforms have no GTFS code**, so they are matched by mode and proximity, and every
artefact says so in its notes:

| Station | OSM metro platform(s) | GTFS metro stops |
|---|---|---|
| Rotterdam | one island area, `level=-2` | 3 stops at one coordinate (lines D, E): all on that island |
| Amsterdam Centraal | east–west line: one area, `level=-2`; line 52: two linear ways, `level=-3` | 51/53/54 → the area (0 and 14 m); 52 → the nearer line-52 way (36 and 74 m) |
| Amsterdam Zuid | two island areas on the viaduct (`layer=1`) | each island holds one 50/51 and one 52 stop, 0–1 m |
| Den Haag | RandstadRail E: linear way, `level=2` | 1 stop, 2 m |
| Schiedam | three areas with refs 1, 2, 20 | 3 stops, 0–2 m |

Mode comes from `subway` / `light_rail` / `train` / `tram` / `bus` tags; untagged platforms take
the mode of the nearest track **on their own plane**.

**Pedestrian network:** `highway=footway|pedestrian|path|corridor|steps`, pedestrian areas
(`area=yes`), platforms themselves, and streets where `foot`/`access` allow. Stairs are
`highway=steps` with `incline`, often `step_count`, sometimes `level=a;b`. Escalators are
`highway=steps` + `conveying`: `forward` at Utrecht and Amsterdam, the older `conveying=yes` +
`oneway=yes` at Rotterdam (all 41). Den Haag and Amersfoort have no escalators mapped. Lifts are
`highway=elevator` nodes joining ways on different levels. Utrecht and Amsterdam use indoor
tagging (`indoor=*`, `level=*`) heavily: Utrecht has 465 walkways with a `level`.

| Station | stairs (incline / step_count / level) | escalators | lift nodes | level crossings |
|---|---|---|---|---|
| Utrecht Centraal | 145 (134 / 85 / 92) | 46 (`forward` 36, `yes` 10) | 21 (+2 lift ways) | 8 |
| Amsterdam Centraal | 107 (80 / 37 / 55) | 58 (`yes` 31, `forward` 27) | 17 | 17 |
| Amsterdam Zuid | 36 (25 / 3 / 2) | 1 | 5 | 2 |
| Rotterdam Centraal | 30 (26 / 25 / 2) | 41 (`yes`+`oneway`) | 8 | 0 |
| Den Haag Centraal | 43 (33 / 8 / 7) | 0 | 6 | 0 |
| Amersfoort Centraal | 18 (16 / 14 / 8) | 0 | 5 | 7 |
| Schiedam Centrum | 18 (6 / 3 / 0) | 2 | 3 | 2 |

None of the routed paths uses a level crossing: every platform pair at these stations has a
tunnel or a bridge.

## Per station

- **Utrecht Centraal:** all 16 GTFS platforms (1–5, 7–9, 11, 12, 14, 15, 18–21) are areas with
  `ref` and `level=0`, one per face (18 and 19 share an edge; 18 has no stairs of its own). The
  concourse above the tracks (`level=1`, indoor) is reached by stairs, most with `step_count`,
  and `conveying=forward` escalators; 7–10 access points per platform. No best path relies on
  an estimate.
- **Amsterdam Centraal:** the train platforms sit on the viaduct (`level=1 layer=1`) as one area
  per section (2a/2b … 15a/15b); GTFS whole-platform stops (2, 4, 5, 7, 8, 10, 15) map to both
  sections. Platforms connect through the passenger tunnels (Middentunnel, Oosttunnel …) at
  street level and down to the metro halls. Many stairs have `level=a;b` but no `step_count`,
  so 480 of 702 best paths include an estimated or level-derived rise.
- **Amsterdam Zuid:** 4 train areas (`layer=1`) and two metro islands on the same viaduct;
  everything connects through the Brittenpassage below. Only 3 of 36 stairs have `step_count`;
  the long stairs (22–25 m in plan) hit the 8 m estimate cap.
- **Rotterdam Centraal:** 13 train areas, one per face (2 is a multipolygon, `level=1`); the
  passenger tunnel is `layer=-1` footways and pedestrian areas; a footbridge over the tracks
  (`bridge=yes layer=1`, 17–18 steps); stairs to the tunnel have `step_count=30`. The metro
  island is `level=-2`; its escalators carry no `incline`/`oneway`.
- **Den Haag Centraal:** terminus. 12 train areas (`level=0`), each reached at its head, so one
  access point per platform; RandstadRail E on the viaduct (`level=2`, linear platform). Platform
  12: lift only (pitfall 5).
- **Amersfoort Centraal:** 8 train areas (`level=0`), sections 4a/4b and 5a/5b, a tunnel with
  `step_count` stairs (27/29 steps); 5b has no stairs of its own (island with 4b/5a).
- **Schiedam Centrum:** 4 train areas and 3 metro areas (refs 1, 2, 20: the metro's own
  numbering, never matched against train codes) on one viaduct level; train 1 ↔ metro is a
  short walk along the deck, other pairs use the tunnel below (2 escalators, rise unmapped).

## How PathFeatures are derived

- **Access points** are the nodes where something leaves the platform (stairs, escalator, lift,
  walkway). `position_m` runs along the platform's main axis from its west (or south) end.
  Paths run access point → access point; the door → access point walk is
  `on_platform_default_m` (20 m: nothing measured yet).
- **Rise of stairs**, best first: override → `step_count` × 0.17 m → level difference × 4.5 m →
  0.5 × mapped length (1–8 m). **Direction**: override → `incline` → levels at both ends
  (including non-walkable `indoor=corridor` levels) → layers/tunnel/bridge → unknown (the
  label says so; the time is then a guess between the up and down speed).
- **Escalators** exist only in their running direction; `conveying=yes` without `oneway`, or
  `reversible`, is usable both ways ("running direction unknown" in the label). Length is
  along the slope.
- **Same physical platform** (same OSM platform, or two faces of one island): one `platform`
  segment of max(10 m, GTFS stop distance), as the engine's heuristic does.
- **Lifts** only when no lift-free path exists (`liftPolicy`); the artefact notes list such pairs.
- **Sanity:** paths longer than 800 m or shorter than the straight line between their access
  points are dropped and reported (none in the current artefacts).

## Gaps and pitfalls found (and what the builder does about them)

1. **Tunnel ways glued to platform outlines** (Rotterdam): footways with `tunnel=yes layer=-1`
   share nodes with the platform areas above them. Treating every outline node as "on the
   platform" made 6 → 14 a flat 69 m walk with no stairs. Nodes now attach to an area only if
   every walkway through them is on the area's plane.
2. **`layer` is a drawing order, not a height** (Schiedam, Amsterdam): platforms carry `layer=1`
   while the paths on them have none. A different plane needs proof: two different `level`s,
   tunnel vs. not, bridge vs. not, or two different explicit layers.
3. **Untagged tram platforms over the metro tunnel** (Amsterdam Stationsplein, A1–A4) were taken
   for metro platforms and grabbed line 52's GTFS stop. Mode inference now only looks at tracks
   on the platform's own plane.
4. **Street stairs above an underground platform** (Amsterdam east–west metro): a stair's
   mid-flight nodes lay inside the metro platform outline. Only stair *ends* can stand on an
   area, and only if the stair's own tags fit the area's level.
5. **Den Haag Centraal 11/12** were rebuilt recently (OSM still has a construction area with
   `opening_date=2026-06-30` around them). Platform 12's stairs are drawn inconsistently (a stair whose both ends
   touch level-1 ways), so OSM connects 12 only by a lift: 24 pairs are lift-only, which the
   engine treats as risk `unknown`. An override can fix it once someone has looked on site.
6. **Den Haag is a terminus:** each train platform has a single access point at its head. The
   20 m door → access point default badly underestimates the walk along a terminus platform
   from the back of a train. This is the v1 "best door" assumption (VehiclePosition in v1.5).
7. **Rises are often estimated:** Amsterdam Zuid has `step_count` on 3 of 36 stairs, Den Haag
   on 8 of 43, Rotterdam's metro escalators have neither `incline` nor `oneway`. Estimates are
   visible in segment labels and counted above.
8. **Ticket gates** (`barrier=gate|turnstile`, e.g. between NS and RET/GVB metro) are walked
   through at walking pace. Checking out and in again costs time that the model does not add.
9. **Untagged footway/track intersections** (Rotterdam 1, Amsterdam 1, Amersfoort 2) are cut,
   never crossed, and listed by `make osm-survey`.
10. **Metro GTFS coordinates are rough:** Rotterdam's three metro stops share one coordinate;
    Amsterdam's line-52 stops are 36 and 74 m from the platform. Matching takes the nearest
    metro platform within 150 m and says so; an override can pin it.

## Overrides

`data/stations/overrides/<complex_id with ':' -> '_'>.yaml`, loaded with
`sprinter_contracts.yamlio` and validated strictly (an unknown key is an error). Every section
is optional. A path that uses an overridden way or link gets `geometry: osm+manual`.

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

No overrides are committed yet: each one should come from looking at the station, not from
guessing at the map.

## Golden case: Rotterdam Centraal 6 → 14 (`data/golden/sch-utr-via-rt.yaml`)

OSM gives one path, chosen by all four profiles, and it matches the owner's note that the stairs
beat the escalator:

| Segment | Length | Rise |
|---|---|---|
| stairs down from platform 6 (30 steps, `step_count`) | 10.4 m | −5.1 m |
| passenger tunnel (footways + pedestrian areas, `layer=-1`) | 77.3 m | 0 |
| stairs up to platform 14 (30 steps) | 10.4 m | +5.1 m |

`horizontal_m` 77.3, stairs 5.1 m up and 5.1 m down, no escalator (the escalators beside the
stairs are 15 m long in plan with no mapped rise: about 14 s each for the running profile,
against 8.5 s down and 9.3 s up by the stairs), no lift, no safety flags, geometry `osm`. The access points are at 271 m along platform 6 and 397 m along platform 14.

| Profile | pathTime | t_needed = alight + onPlatform + path + door lead + reserve | slack in 120 s |
|---|---|---|---|
| relaxed | 96.9 s | 20 + 15.4 + 96.9 + 20 + 10 = 162.2 s | −42 s |
| brisk | 68.8 s | 12 + 11.1 + 68.8 + 20 + 5 = 117.0 s | +3 s |
| **running** | **41.9 s** | 8 + 6.3 + 41.9 + 20 + 3 = **79.2 s** | **+41 s** |
| sprint | 31.3 s | 5 + 4.4 + 31.3 + 20 + 0 = 60.7 s | +59 s |

The owner, running, made it "just" (~10 s spare), so the running profile is about 30 s more
optimistic than the observation. The likely cause is the door → access point walk: the owner
sat halfway the front coach, and a 20 m best-door default cannot represent that (about 100 m
more at 3.2 m/s); crowding in the 08:00 tunnel may add to it. The station data is not the place
to fix this (rule 5): it is a VehiclePosition (v1.5) and calibration question for the owner.

## Licence

OSM data is © OpenStreetMap contributors, ODbL 1.0. The artefacts are a derived database: each
one carries the attribution in its `notes`, and they are share-alike if ever published
(`docs/data-sources.md` §7).
