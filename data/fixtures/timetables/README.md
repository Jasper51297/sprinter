# Frozen timetable fixtures

Golden and negative test cases are pinned to these fixtures, so test results don't change when
the live timetable does. **Never regenerate a fixture in place without checking every case pinned
to it.** To add a newer timetable, add a new fixture directory instead.

| Fixture | Service dates | Timetable | Contents |
|---|---|---|---|
| `tt2026_20261211` | Fri 11 + Sat 12 Dec 2026 | NS 2026 (last days before the change) | rail (route_type 2) + metro (1) |
| `tt2027_20261214` | Mon 14 + Tue 15 Dec 2026 | NS 2027 (from Sun 13 Dec 2026) | rail (route_type 2) + metro (1) |
| `tt2027_20261214_tram` | Mon 14 + Tue 15 Dec 2026 | NS 2027 (from Sun 13 Dec 2026) | rail (2) + metro (1) + tram (0) |
| `tt2027_20261214_bus` | Mon 14 + Tue 15 Dec 2026 | NS 2027 (from Sun 13 Dec 2026) | rail (2) + metro (1) + tram (0) + the bus (3) routes of two boxes |

The golden and negative cases and the NS baseline recordings are pinned to `tt2027_20261214`.
`tt2027_20261214_tram` is the same feed and dates with trams added: per service day 7,646 tram
trips (GVB 3,257, HTM 2,390, RET 1,663, U-OV 336) stopping at 1,275 tram stops in 628 stop
areas.

`tt2027_20261214_bus` is the tram fixture with the bus routes added that stop at least once
inside one of two boxes (south, west, north, east in degrees): Utrecht 52.027, 5.077, 52.092,
5.252 (Utrecht Centraal, Nieuwegein City, Zeist Busstation) and Rotterdam 51.885, 4.464, 51.926,
4.560 (Rotterdam Centraal, Zuidplein, Capelsebrug). Such a route is kept whole, stops outside
the boxes included. Per service day: 13,578 bus trips on 120 routes (U-OV 8,622, RET 2,636,
Qbuzz 975, Transdev 529, Connexxion 414, Arriva 193, EBS 149, Doorzeeland 40, and NS's
replacement bus Maarssen–Utrecht Centraal 20), stopping at 3,555 bus stops in 1,611 stop areas
(327 with a platform code). Its `provenance.json` records the boxes.

The station maps (`data/stations/`) are built for the targets in
`data/fixtures/station-targets/targets.csv`: every complex with two or more platforms, one of
them a train, metro or tram platform, of the same source feed on the same dates, bus stops of
the whole country included. `make station-targets` writes that file (and its `provenance.json`,
with the feed's sha256) from the downloaded feed; its train, metro and tram platforms are those
of `tt2027_20261214_tram`.

Each directory has `gtfs.zip`, a valid GTFS subset normalised to `calendar_dates.txt` and
valid only on its service dates. It also has `provenance.json`, which records the source file,
its SHA-256, the feed version, the filters and the row counts.

## Source

All four were cut from `https://gtfs.ovapi.nl/nl/NL-20261211.gtfs.zip`:
- 282,815,089 bytes, last modified 2026-12-11 16:54 GMT.
- feed_version 9760, valid 20261211–20271211.
- SHA-256 `5b6d442d74f8bcfdfc2b5875b33a1f7851347dd9212a5bd9c21fcda8f16ee246`.

OVapi keeps dated copies under `https://gtfs.ovapi.nl/nl/archive/`.

The feed is CC0-1.0. Its `shapes.txt` (ODbL) and `ticketing_*` files (CC-BY-NC-ND) are
excluded, so the fixtures are CC0.

To rebuild:

```bash
mkdir -p data/raw/gtfs-nl/NL-20261211
curl -A "<your contact string>" -o data/raw/gtfs-nl/NL-20261211/NL-20261211.gtfs.zip \
  https://gtfs.ovapi.nl/nl/archive/NL-20261211.gtfs.zip   # or /nl/NL-20261211.gtfs.zip while current
shasum -a 256 data/raw/gtfs-nl/NL-20261211/NL-20261211.gtfs.zip   # must match the hash above
make fixtures
```

`make fixtures FEED_DIR=/path/to/gtfs-nl` (and `make station-targets FEED_DIR=…`) reads the
source from another directory (the one that
holds `NL-20261211/`); `FIXTURES=dir` writes the fixtures elsewhere, for example to compare them
with the committed ones, and `FIXTURE_WORKDIR=dir` sets the scratch directory for extraction
(default `data/raw`).

The subset tool is deterministic: the same source produces byte-identical `gtfs.zip` files.
