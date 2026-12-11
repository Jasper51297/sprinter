# Data sources: what is verified, and how

Every fact below is tagged with how it was established:

- **[feed]**: checked directly in downloaded data (date given)
- **[primary]**: the operator's own documentation or site
- **[secondary]**: third-party code, recorded responses or write-ups
- **[unverified]**: plausible but not confirmed

Re-check anything [secondary] or [unverified] before building on it, and update this file when you do.

Last research pass: **2026-12-11** (NS API re-verified live the same day).

## 1. GTFS-NL static timetable (OVapi)

- **URL:** `https://gtfs.ovapi.nl/nl/gtfs-nl.zip`. Also published as a dated copy, `.../nl/NL-YYYYMMDD.gtfs.zip`; archive back to 2026-01-01 under `/nl/archive/`. [primary]
- **Source:** converted from the NDOV "koppelvlakken" data. Rebuilt roughly daily; the operational day starts at 03:00 UTC. [primary] README: <https://gtfs.ovapi.nl/README>
- **Licence:** `licenses.txt` inside the feed says CC0-1.0 for the feed, **ODbL-1.0 for `shapes`**, and **CC-BY-NC-ND-4.0 for `ticketing_*`**. Our fixtures and snapshots exclude shapes and ticketing. [feed 2026-12-11]
- **Size:** 283 MB zipped; `stop_times.txt` is 1.24 GB uncompressed. Feed 9760 is valid 20261211–20271211, so one download covers both the 2026 and 2027 NS timetables. [feed 2026-12-11]
- **Files:** agency, calendar_dates (no calendar.txt), feed_info, routes, shapes, stop_times, stops, transfers, trips, licenses, ticketing_*. **No pathways.txt or levels.txt**, so there is no indoor station geometry. [feed]
- **route_type:** basic types only.
  - `1` = metro: GVB 5 routes, RET 5 routes.
  - `2` = rail: NS, NSI, ARR, BN, RNET, RRREIS, IFF:DB, IFF:NMBS, …
  - IFF replacement buses ("Snelbus ipv trein") are route_type 3, so filtering on route_type 2 excludes them correctly. [feed]
- **Platforms:**
  - Train platforms are child stops (`location_type 0`) of a `stoparea:*` parent (`location_type 1`), with a string `platform_code`.
  - **`5`, `5a` and `5b` are separate stops.** Combined codes like `1-2` exist.
  - The parent's `stop_code` is the IFF station code (`asdz`, `ut`).
  - **Metro stops have no `platform_code`.** At Amsterdam Zuid they share the NS stop area (`stoparea:18146`). [feed]
- **Trips:** `realtime_trip_id` = `IFF:<type>:<train number>` for rail (`GVB:1:3173`, `RET:182:174373` for metro). `trip_short_name` = train number. [feed]
- **transfers.txt:** 73,367 rows, trip-to-trip **between specific platform stops**.
  - Types: 0 = 65,583; 1 = 385; 3 = 6,932; null = 467.
  - **`min_transfer_time` is always empty.** These rows come from NS IFF `changes.dat` (allowed / preferred / not allowed). [feed; origin: secondary]

- **Interchanges split across stop areas:**
  - 16 train/metro interchanges have their metro in a separate stop area under a different id, sometimes with a different name ("Centraal Station" for Amsterdam Centraal). All 16 are within 165 m of the rail station. [feed 2026-12-11]
  - The builder merges them (decision D11).
  - Some RET metro stop areas are named **"Onbekend"** (unknown), up to 19 km apart, so names alone are not a safe key. [feed]
- **Train numbers:**
  - Some train numbers are unusual: the 08:05 Rotterdam → Leeuwarden Intercity is `28527` in the 2027 timetable, and the same slot was `700827` on 11 Dec. [feed]
  - Cases can identify trains by time + platform instead.
- **Station names:** "Schiedam Centrum" (code `sdm`) is the NS name; "Schiedam Centraal" does not exist. [feed]

## 2. GTFS-Realtime (OVapi)

- **Endpoints:** `https://gtfs.ovapi.nl/nl/{tripUpdates,trainUpdates,vehiclePositions,alerts}.pb`, all updated every 60 s. Sizes about 4.7 / 2.2 / 0.6 / 0.7 MB. [primary]
- **Extension proto:** <https://gtfs.ovapi.nl/nl/gtfs-realtime-OVapi.proto> [primary]
  - Stop time update: **`scheduled_track`, `actual_track`**, `station_id`, `stop_headsign`.
  - Trip descriptor: `realtime_trip_id`, `trip_short_name`, `commercial_mode_id`.
- **trainUpdates** holds rail only (IFF trips, IFF station codes, tracks like `5b` and `1-2`). **tripUpdates** holds everything else, including GVB metro 50–54 and RET metro. [primary, observed]
- **Observed structure** (one fetch of each feed, 2026-12-11 ~19:20) [feed 2026-12-11]:
  - Both send `ETag` and `Last-Modified`; the payloads were 2.1 MB (trainUpdates, 3,180 trips)
    and 2.7 MB (tripUpdates, 5,966 trips).
  - trainUpdates: **`stop_sequence` is never set**. Stops carry `stop_id` (a GTFS platform
    stop), the OVapi `station_id` (IFF code) and `scheduled_track` / `actual_track`
    (`actual_track` only when it differs: 493 of 55,742 stops). Passing points appear as
    `SKIPPED` stops without times (about 16,000). Trip ids are the GTFS `trip_id`;
    `realtime_trip_id` (`IFF:IC:3567`) and `trip_short_name` are always set. Added trains use
    trip ids like `2026-12-11:IFF:ST:37028`.
  - tripUpdates: `stop_sequence` and `stop_id` are set; no tracks. **GVB metro trips carry no
    OVapi `realtime_trip_id`**, so they can only be matched on the GTFS `trip_id`.
  - Matching against the same day's GTFS (fixture `tt2026_20261211`): 3,052 of 3,180 train
    trips match on `realtime_trip_id` + `start_date` (the rest are added trains); 45 such keys
    belong to two GTFS trips on one date. Every rail stop that matches a scheduled stop does so
    on `stop_id` or `station_id`.
- **Bindings:** `server/src/sprinter_data/realtime/proto/` holds both .proto files verbatim
  (GTFS-RT from github.com/google/transit, Apache-2.0; the OVapi extension, CC BY 3.0) and the
  generated Python code (`make proto`).
- **Etiquette:** identify yourself in the User-Agent, use If-Modified-Since / If-None-Match, accept gzip. No numeric limit is stated, but the research agent was answered **HTTP 429 after ~20 requests in ~4 minutes**. Poll ≤1 per feed per minute and honour Retry-After. [primary + observed]

## 3. NS IFF via NDOV Loket / GOVI

- **URL:** `https://data.ndovloket.nl/ns/ns-latest.zip`, about 9.6 MB. [primary]
- **Spec:** <https://data.ndovloket.nl/docs/iff/Publicatiedocument%20IFF_%20v.1.5.pdf> [primary]
  - `stations.dat` contains NS's **standard change time per station**, in minutes.
  - `changes.dat` lists train-to-train exceptions (0 not allowed, 1 allowed, 2 preferred), without minutes.
  - `contconn.dat` (inter-station walking) is specified but **missing from the current zip**.
  - **There are no platform-pair change times anywhere.**
- **Access terms are ambiguous.** The site root carries a CC0 licence file, but NS's spec says access is "geregeld met een abonnement" and the GOVI FAQ asks users to register and sign an agreement. **Action:** register / confirm terms before using IFF in production. Until then pass 1 uses ModeConfig defaults. [primary]
- **Historical KV6/KV15 archives:** available on request, at cost. [primary] <https://govi.nu/faq.html>

## 4. NS Reisinformatie API

The NS portal hides API listings, quotas and OpenAPI definitions behind a login. Facts marked
[primary: live API 2026-12-11] were confirmed with our key by `make ns-check` and `make
verify-record` (about 60 calls in total). Everything else is still [secondary].

- **Base URL:** `https://gateway.apiportal.ns.nl/reisinformatie-api`, auth header
  `Ocp-Apim-Subscription-Key`. [primary: live API 2026-12-11]
- **Endpoints** that answered HTTP 200 with the free key [primary: live API 2026-12-11]:
  - `/api/v2/departures?station=UT`
  - `/api/v2/journey?train={number}` (optional `dateTime`; without it NS returns today's train)
  - `/api/v3/trips?fromStation=UT&toStation=ASD&dateTime=...` (station codes in upper case)
  - `/api/v2/stations`: 785 stations (397 with `land` = `NL`), with `code`, `UICCode`,
    `EVACode`, `namen.{lang,middel,kort}`, `sporen[].spoorNummer`, `stationType`.
  - Not yet called: `/api/v2/arrivals`, `/api/v3/disruptions`. The free key's door-to-door
    restriction (`API_KEY_NOT_ALLOWED_TO_PLAN_DOOR_TO_DOOR`) is still [secondary].
- **Timestamps** look like `2026-12-14T08:09:00+0100`: ISO 8601 with an offset *without* a
  colon. Departures add `plannedTimeZoneOffset` / `actualTimeZoneOffset` (minutes).
  [primary: live API 2026-12-11]
- **Station identity differs per endpoint** [primary: live API 2026-12-11]:
  - trips v3 leg `origin` / `destination` carry `stationCode` (and `uicCode`, `uicCdCode`);
  - departures `routeStations[]` and journey `stops[].stop` carry **only `uicCode`** and a name,
    no station code. Mapping them to IFF codes needs `/api/v2/stations` (`UICCode` -> `code`).
- **Track fields** [primary: live API 2026-12-11]:
  - departures: `plannedTrack` / `actualTrack`;
  - journey: per stop, inside `arrivals[]` and `departures[]` (`plannedTrack`, `actualTrack`,
    `plannedTime`, `actualTime`, `delayInSeconds`, `cancelled`), not on the stop itself. Stop
    `status` is `ORIGIN`, `STOP`, `PASSING` or `DESTINATION`; `PASSING` stops have no calls;
  - trip-leg `origin` / `destination`: `plannedTrack` / `actualTrack`; trip-leg `stops[]`:
    `plannedArrivalTrack`, `actualArrivalTrack`, `plannedDepartureTrack`, `actualDepartureTrack`.
  - There is no "track changed" flag; compare planned and actual.
- **Trips v3** [primary: live API 2026-12-11]:
  - Each answer holds 5-7 itineraries, starting slightly *before* the requested time.
  - Per trip: `status` (`NORMAL` seen), `transfers`, `plannedDurationInMinutes`, `optimal`,
    `realtime`, `crowdForecast`, `punctuality`, fares, `legs[]`.
  - Per leg: `travelType` (`PUBLIC_TRANSIT`, `WALK`), `product.{number,type,categoryCode,
    operatorCode}` (`type` = `TRAIN`), `cancelled`, `changePossible`, `crowdForecast`,
    `punctuality`, `shorterStock`, `stops[]`, `journeyDetailRef`.
  - `transferMessages` did not appear in the answers we saw [unverified]. There is no
    minimum-change-time field.
  - `disabledTransportModalities=BUS,TRAM,METRO,FERRY` is accepted (HTTP 200), but its effect is
    unconfirmed: a Schiedam Centrum -> Rotterdam Blaak query returned train-only itineraries with
    and without it. Station-to-station planning appears to be train-only anyway. The baseline
    normaliser drops any itinerary with a non-train public-transport leg regardless.
  - Train numbers match GTFS-NL: all 711 train numbers in the 50 baseline recordings exist in
    fixture `tt2027_20261214` on the same service dates.
- **Rate limit:** responses carry **no rate-limit headers** (only gateway headers: CloudFront
  `x-amz-*`, `x-azure-ref`, `correlation-id`). About 60 calls at >= 1.5 s spacing drew no 429.
  The quota itself is still unknown; keep designing for ~300 requests per 5 minutes plus a
  possible daily cap (~5,000). [primary: live API 2026-12-11 for the headers; quota secondary]
- **Terms** (<https://apiportal.ns.nl/voorwaarden>) [primary]:
  - Respect server capacity; NS may cut off access.
  - **No NS logo.**
  - Don't manipulate data so that incorrect information spreads. We clearly label our estimates as ours.
- **Composition:** Virtual Train API `/virtual-train-api/api/v1/trein/{number}/{station}`, with fields `materieeldelen`, `lengteInMeters`, `perronVoorzieningen` (PERRONLETTER sectors), reportedly on the free tier. [secondary] v1.5. Journey stops already expose `plannedStock` / `actualStock` (`trainType`, `numberOfParts`, `trainParts[]`) and `platformFeatures`. [primary: live API 2026-12-11]

## 5. Door closing (NS)

- NS: "De vertrektijd op de borden is niet de tijd tot wanneer u nog in kunt stappen." The whistle means boarding is over. [primary, ns.nl via web.archive.org, 2026-06/07]
- A head conductor puts the whistle at **15–20 s before departure**, with closing taking 5–10 s. [primary, same source]
- This is why the NS door-close lead is **20 s** (decision M2).

## 6. Historical delays (Rijden de Treinen)

- **Page:** <https://www.rijdendetreinen.nl/en/open-data/train-archive> [primary]
- **Content:** every train service since 2019 with per-stop arrival and departure delay (minutes), cancellations, and planned vs actual platform.
- **Format:** gzipped CSV per year (~370 MB) or per month (~31 MB). Monthly files appear around the 4th.
- **Licence:** **CC BY 4.0**. Attribution is required in the app and README.
- **Use:** the rail delay and platform-change risk model (decision R1).
- **Also seen, unofficial:** <https://trein.fwrite.org>, a raw archive of NS DVS/KV6 feeds from 2011 on (CC BY 4.0). A possible metro history source.

## 7. OpenStreetMap

- The only open source of indoor station geometry (GTFS-NL has no pathways).
- **Source:** Geofabrik Netherlands extract. The URL moved to `https://download.geofabrik.de/europe/netherlands/netherlands-latest.osm.pbf` (the old `europe/netherlands-latest.osm.pbf` answers 301), which redirects to a dated file (`netherlands-261210.osm.pbf`). Geofabrik publishes an `.md5` next to it. [primary, 2026-12-11]
- **Downloaded once** by `make osm-download` into `data/raw/osm/` (gitignored): 1,416,234,585 bytes, sha256 `1510405c0027603a575815ab1142927a373e71d1b9e490d542e7dbbe2a104970`, replication timestamp `2026-12-10T21:21:06Z` (from the PBF header). The provenance is recorded next to the file and copied into every station artefact (`source_sha256`, `osm_timestamp`). [feed 2026-12-11]
- **Clipped locally** with pyosmium (400 m around each target complex, ~3 min for seven stations); the public Overpass API is not used (it was overloaded on 2026-12-11).
- **Coverage:** surveyed in `docs/station-coverage.md`. All seven Phase 3 targets (ut, asd, asdz, rtd, gvc, amf, sdm) have every GTFS platform mapped and every platform pair routed; known gaps are listed there (e.g. Den Haag platform 12 is reachable only by lift in OSM). [feed 2026-12-11]
- **Licence:** ODbL 1.0. Show "© OpenStreetMap contributors" with a link to <https://www.openstreetmap.org/copyright>. The station artefacts in `data/stations/` are a derivative database: each carries this attribution in its `notes`, and they are share-alike if ever published.
