# Data sources: what is verified, and how

Every fact below is tagged with how it was established:

- **[feed]**: checked directly in downloaded data (date given)
- **[primary]**: the operator's own documentation or site
- **[secondary]**: third-party code, recorded responses or write-ups
- **[unverified]**: plausible but not confirmed

Re-check anything [secondary] or [unverified] before building on it, and update this file when you do.

Last research pass: **2026-12-11**.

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

The NS portal now hides API listings, quotas and OpenAPI definitions behind a login, so most of what follows is [secondary]. Re-verify against the portal with the key.

- **Base URL:** `https://gateway.apiportal.ns.nl/reisinformatie-api`, auth header `Ocp-Apim-Subscription-Key`. [secondary]
- **Endpoints** [secondary]:
  - `/api/v2/departures`, `/api/v2/arrivals`
  - `/api/v3/trips` (free key: station-to-station only, `API_KEY_NOT_ALLOWED_TO_PLAN_DOOR_TO_DOOR`)
  - `/api/v2/journey?train={number}`
  - `/api/v3/disruptions`, `/api/v2/stations`
- **Track fields:** `plannedTrack` / `actualTrack` on departures, journey stops and trip-leg origin/destination. Trip-leg stops use `plannedArrivalTrack`, `actualDepartureTrack`, …. There is no "track changed" flag; compare the two. [secondary]
- **Trips** exposes `crowdForecast`, `changePossible`, `transferMessages`, `punctuality`, `shorterStock`. There is no minimum-change-time field. Train-only via `disabledTransportModalities=BUS,TRAM,METRO,FERRY`, which is undocumented. [secondary]
- **Rate limit:** unverified. Design for ~300 requests per 5 minutes per key plus a possible daily cap (~5,000). [secondary]
- **Terms** (<https://apiportal.ns.nl/voorwaarden>) [primary]:
  - Respect server capacity; NS may cut off access.
  - **No NS logo.**
  - Don't manipulate data so that incorrect information spreads. We clearly label our estimates as ours.
- **Composition:** Virtual Train API `/virtual-train-api/api/v1/trein/{number}/{station}`, with fields `materieeldelen`, `lengteInMeters`, `perronVoorzieningen` (PERRONLETTER sectors), reportedly on the free tier. [secondary] v1.5.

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
