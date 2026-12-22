# Data sources: what is verified, and how

Every fact below is tagged with how it was established:

- **[feed]**: checked directly in downloaded data (date given)
- **[primary]**: the operator's own documentation or site
- **[secondary]**: third-party code, recorded responses or write-ups
- **[unverified]**: plausible but not confirmed

Re-check anything [secondary] or [unverified] before building on it, and update this file when you do.

Facts were last checked on **2026-12-11**, the NS API facts against the live API; NS IFF (section 3) and NS Virtual Train (section 4) on **2026-12-15**.

## 1. GTFS-NL static timetable (OVapi)

- **URL:** `https://gtfs.ovapi.nl/nl/gtfs-nl.zip` (the worker's nightly download, conditional GET). Also published as a dated copy, `.../nl/NL-YYYYMMDD.gtfs.zip`; archive back to 2026-01-01 under `/nl/archive/`. [primary]
- **Source:** converted from the NDOV "koppelvlakken" data. Rebuilt roughly daily; the operational day starts at 03:00 UTC. [primary] README: <https://gtfs.ovapi.nl/README>
- **Licence:** `licenses.txt` inside the feed says CC0-1.0 for the feed, **ODbL-1.0 for `shapes`**, and **CC-BY-NC-ND-4.0 for `ticketing_*`**. Sprinter's fixtures and snapshots exclude shapes and ticketing. [feed 2026-12-11]
- **Size:** 283 MB zipped; `stop_times.txt` is 1.24 GB uncompressed. Feed 9760 is valid 20261211–20271211, so one download covers both the 2026 and 2027 NS timetables. [feed 2026-12-11]
- **Files:** agency, calendar_dates (no calendar.txt), feed_info, routes, shapes, stop_times, stops, transfers, trips, licenses, ticketing_*. **No pathways.txt or levels.txt**, so there is no indoor station geometry. [feed]
- **route_type:** basic types only.
  - `0` = tram: GVB 16 routes, HTM 16, RET 9, U-OV 3 (routes running on 14–15 Dec 2026). On Monday 2026-12-14 they run 7,646 trips (GVB 3,257, HTM 2,390, RET 1,663, U-OV 336) with 178,762 stop times. [feed 2026-12-11]
  - `1` = metro: GVB 5 routes, RET 5 routes.
  - `2` = rail: NS, NSI, ARR, BN, RNET, RRREIS, IFF:DB, IFF:NMBS, …
  - `3` = bus, the largest part of the feed: on Monday 2026-12-14 the bus trips have 2.0 million stop times, against 0.29 million for train, metro and tram together; Monday 14 to Friday 18 December hold 11.5 million stop events of all modes on 607,000 trip instances. 95 % of bus stop times are not timing points (`timepoint` 0: the published time is an estimate). NS's replacement buses ("Stopbus ipv trein", "Snelbus ipv trein", "Taxibus ipv trein", agency `NS`) are route_type 3 too. [feed 2026-12-11]
- **Platforms:**
  - Train platforms are child stops (`location_type 0`) of a `stoparea:*` parent (`location_type 1`), with a string `platform_code`.
  - **`5`, `5a` and `5b` are separate stops.** Combined codes like `1-2` exist.
  - The parent's `stop_code` is the IFF station code (`asdz`, `ut`).
  - **Metro stops have no `platform_code`.** At Amsterdam Zuid they share the NS stop area (`stoparea:18146`). [feed]
  - **Most tram stops have no `platform_code` either:** 80 of the 1,275 tram stops in service on 2026-12-14 have one, a letter with an optional digit (`C`, `A3`, `H1`). The 1,275 tram stops lie in 628 stop areas; no tram stop is also served by a metro trip. [feed 2026-12-11]
  - **Bus stops:** 1,650 of the 41,996 bus stops have a `platform_code`, the letters of a bus station's platforms (`A` to `M`). Bus stop areas are named "town, stop" ("Amsterdam, Leidseplein", "Ede, Station Ede-Wageningen"), while tram and metro stop areas mostly carry the stop's name alone ("Leidseplein"); some HTM and RET bus stop areas have no town either ("Madurodam", "Kralingse Zoom"). [feed 2026-12-11]
- **Trips:** `realtime_trip_id` = `IFF:<type>:<train number>` for rail (`GVB:1:3173`, `RET:182:174373` for metro; `GVB:6:35032`, `HTM:9:90003`, `RET:1702:648715` and, for U-OV, `CXX:U020:1` for tram). `trip_short_name` = train number for rail; for metro and tram it is the operator's trip number. [feed]
- **transfers.txt:** 73,367 rows, trip-to-trip **between specific platform stops**.
  - Types: 0 = 65,583; 1 = 385; 3 = 6,932; null = 467.
  - **`min_transfer_time` is always empty.** These rows come from NS IFF `changes.dat` (allowed / preferred / not allowed). [feed; origin: secondary]

- **Interchanges split across stop areas:**
  - 16 train/metro interchanges have their metro in a separate stop area under a different id, sometimes with a different name ("Centraal Station" for Amsterdam Centraal). All 16 are within 165 m of the rail station. [feed 2026-12-11]
  - Tram stops are separate stop areas too, often named after the street or square rather than the station. Measured stop area to stop area, as the snapshot builder measures, for the tram stop areas in service on 2026-12-14: the tram stops that serve a station lie up to 308 m from its stop area (Waldorpstraat / Station HS 264 m and Rijswijkseplein 267 m from Den Haag HS, Rijswijk Station 273 m from Rijswijk, Utrecht CS Jaarbeursplein 276 m from Utrecht Centraal, Margarethaland 276 m from Den Haag Mariahoeve, Station Zuid 304 m from Amsterdam Zuid, Kootsekade 308 m from Rotterdam Noord, Varkenoordseviaduct 308 m from Rotterdam Zuid); the next tram stops lie 347 m (Soetendaalseweg, Rotterdam Noord), 378 m (the other Rijswijkseplein stop area, Den Haag HS) and 392 m (Keizerstraat, Rotterdam Blaak) from a station. [feed 2026-12-11]
  - Tram/metro interchanges with different names lie 28–197 m apart: Delfshaven metro / Delfshaven 28 m, Leidschenveen Centrum / Leidschenveen 51 m, Dintelstraat / Europaplein 148 m, Mr. Visserplein / Waterlooplein and Weena / Stadhuis 156 m, Museumpark / Eendrachtsplein 179 m, Station Nieuwland / Schiedam Nieuwland 187 m, Keizerstraat / Beurs 197 m. The next tram stops lie 216 m (Jan Tooropstraat / Jan van Galenstraat), 223 m and 226 m from a metro stop area. Same-named tram and metro stop areas (Beurs, Marconiplein, Oostplein and others) lie 20–138 m apart. [feed 2026-12-11]
  - Bus stop areas named after their station ("Houten, Station", "Utrecht, CS Jaarbeursplein") lie a median 58 m from the station's stop area: 454 of them within 250 m, the farthest within 250 m at Arnhem Centraal (254 m), Ede-Wageningen (271 and 280 m) and Rijswijk (280 m); within 400 m a few more (Houten 302 and 306 m, Amsterdam, Station Zuid 304 m, Lent, Station Lent/Laauwikstr. 342 m from Nijmegen Lent). 136 bus stop areas whose name names no station lie within 250 m of one too, so distance alone does not tell a station's own bus stops from the streets around it. [feed 2026-12-11, Monday 14 Dec]
  - Bus and tram or metro stop areas: 188 bus stop areas have the name of a tram or metro stop area within 250 m once the bus name's town is left out; 90 differently named ones lie within 100 m (Rhoon Metro 12 m, Capelsebrug Hoog 42 m and Laag 96 m from Capelsebrug, Zuidplein Hoog 40 m and perron A 78 m from Zuidplein), with no gap in the distances that would separate interchanges from neighbours. [feed 2026-12-11, Monday 14 Dec]
  - The snapshot builder merges a metro stop area into the nearest rail stop area within 250 m (decision D11), a tram stop area into the nearest rail stop area within 320 m or else the nearest metro stop area within 200 m (decision D31), a bus stop area into the nearest rail stop area within 150 m (400 m when its name names a station) or else the nearest metro or tram stop area within 100 m (250 m when the names are equal without the bus name's town) (decision D32), and same-named stop areas within 250 m into one complex (`docs/snapshot-format.md`, "Complexes").
  - Some RET metro stop areas are named **"Onbekend"** (unknown), up to 19 km apart, so names alone are not a safe key. Their stops carry the real name ("Maassluis, Steendijkpolder"): in the 2026-12-11 feed, Hoek van Holland Strand, Maassluis Centrum, Steendijkpolder and Vlaardingen Centrum. The snapshot builder names such a complex after its stops (`docs/snapshot-format.md`, "Complexes"). [feed]
- **Train numbers:**
  - Some train numbers are unusual: the 08:05 Rotterdam → Leeuwarden Intercity is `28527` in the 2027 timetable and `700827` in the 2026 timetable (11 Dec). [feed]
  - Cases can identify trains by time + platform instead.
- **Station names:** "Schiedam Centrum" (code `sdm`) is the NS name; "Schiedam Centraal" does not exist. [feed]

## 2. GTFS-Realtime (OVapi)

- **Endpoints:** `https://gtfs.ovapi.nl/nl/{tripUpdates,trainUpdates,vehiclePositions,alerts}.pb`, all updated every 60 s. Sizes about 4.7 / 2.2 / 0.6 / 0.7 MB. [primary]
- **Extension proto:** <https://gtfs.ovapi.nl/nl/gtfs-realtime-OVapi.proto> [primary]
  - Stop time update: **`scheduled_track`, `actual_track`**, `station_id`, `stop_headsign`.
  - Trip descriptor: `realtime_trip_id`, `trip_short_name`, `commercial_mode_id`.
- **trainUpdates** holds rail only (IFF trips, IFF station codes, tracks like `5b` and `1-2`). **tripUpdates** holds everything else, including GVB metro 50–54 and RET metro. [primary, observed]
- **Used by Sprinter:** the worker polls `trainUpdates` and `tripUpdates` (`server/src/sprinter_data/realtime/poller.py`); `vehiclePositions` and `alerts` are not used. It maps their trips onto the current snapshot and writes the realtime overlay file the API reads (`docs/snapshot-format.md`, "Realtime overlay file").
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
- **Etiquette:** identify yourself in the User-Agent, use If-Modified-Since / If-None-Match, accept gzip. No numeric limit is stated; on 2026-12-11 a client got **HTTP 429 after ~20 requests in ~4 minutes**. The poller asks at most once per feed per minute and honours Retry-After. [primary + observed]
- **Sprinter's realtime archive.** The worker keeps what it polls (`server/src/sprinter_data/realtime/archive.py`): per feed, trip and stop, a row each time a value changes, the stop being known by its `stop_sequence`, stop id and IFF station code rather than its place in the update (fetch time, service date, realtime and GTFS trip ids, train number, trip cancelled, stop index, `stop_sequence`, stop id, IFF station code, arrival and departure delay in seconds, scheduled and actual track, skipped), in one folder per service date (`<data>/archive/realtime/date=YYYY-MM-DD/`), compacted to `part-0.parquet` the night after. Nothing is deleted. It is the source of the metro, tram and bus delay history (decision R5, `docs/risk-model.md`): each folder also holds that day's summary (`line-delays-v2.parquet`), and the fitted model is `<data>/models/line-delay-model.arrow`. The archive, the summaries and the model stay on the server that recorded them: they are derived from NDOV data via OVapi, and Sprinter publishes none of them (`data/archive/` and the model file are gitignored, and the image build leaves `data/` out).
  - What the fit can rely on: `tripUpdates` gives `stop_sequence` and `stop_id` for every stop, delays in seconds against the GTFS times, and for GVB metro no `realtime_trip_id` (the GTFS trip id gives the line). An arrival delay may be a prediction; the last one recorded for a stop is the feed's final value, which is the measured arrival only when the feed kept updating the trip until it got there. [observed structure as above; the last point is unverified]
  - Whether OVapi leaves out the stops a vehicle has passed is not established: the one fetch of each feed described above shows one moment, not how a trip's stop list changes over time. The archive does not depend on it (a stop is compared with its own previous values), and when passed stops stay in the update, their values simply stop changing. [unverified]

## 3. NS IFF via NDOV Loket / GOVI

- **URL:** `https://data.ndovloket.nl/ns/ns-latest.zip`, about 9.6 MB. It answers HTTP 200 without a login, sends `ETag` and `Last-Modified`, and answers 304 to a matching `If-None-Match`. The zip of 2026-12-08 holds 17 `.dat` files, among them `stations.dat`, `changes.dat`, `timetbls.dat` and `footnote.dat`. [feed 2026-12-15]
- **Spec:** <https://data.ndovloket.nl/docs/iff/Publicatiedocument%20IFF_%20v.1.5.pdf> [primary]
  - `stations.dat` contains NS's **standard change time per station**, in minutes, and a "maximum change time".
  - `changes.dat` lists train-to-train exceptions (0 not allowed, 1 allowed, 2 preferred), without minutes.
  - `contconn.dat` (inter-station walking) is specified but **missing from the zip** (checked 2026-12-11 and 2026-12-15).
  - **There are no platform-pair change times anywhere.**
- **`stations.dat` as published** (IFF version 16, valid 2026-12-07 to 2027-12-11) [feed 2026-12-15]:
  - Code page 1252 (names such as "Feanwâlden" and "Düsseldorf Hbf"), `\r\n` line ends.
  - Header line `@100,07122026,11122027,0016,IFF Standaard uit RIF`: company, valid from and valid until (`DDMMYYYY`), version, description.
  - 811 records of ten comma-separated, space-padded fields: transfer station (0/1), station code (lowercase, as GTFS-NL's `stop_code`), standard change time, maximum change time, country code, a time-zone field, three fields Sprinter does not read, and the name.
  - The maximum change time equals the standard change time in all 811 records.
  - 412 records are transfer stations. The Dutch ones have 2 min (129), 4 min (235) or 5 min (44), except Eindhoven Stadion (0 min). Three transfer stations abroad (Flensburg, Frankfurt Flughafen Regionalbahnhof, København H) have 0 min. The 399 other records (stations abroad and a few Dutch special stops) have 0 min, except one German station with 2 min.
- **Access and licence:** using IFF needs the GOVI/NDOV user agreement; the project's maintainer signed it on 2026-12-15. Article 3.1 of that agreement: "Afnemer mag brongegevens, al dan niet in bewerkte vorm, doorleveren aan partijen onder een CC0 vrijwaring." Data derived from IFF may therefore be published, but only under CC0 1.0. [primary]
- **Use in Sprinter** (decision D28):
  - `make ns-change-times` (`server/src/sprinter_data/ns/iff.py`) downloads the zip with a generic User-Agent (no contact details), reads only `stations.dat`, and writes `data/official/ns-change-times.csv`: every transfer station with a standard change time of at least 2 minutes (408 stations; transfer stations with less are left out and listed by the refresh), in seconds, under CC0 1.0. It runs only when `SPRINTER_NDOV_AGREEMENT=signed`. `data/official/README.md` describes the file.
  - The snapshot builder gives each complex whose IFF code is in the file that time as `standard_change_s`; every other complex gets `-1` (unknown). Where no official change rule from GTFS `transfers.txt` decides a change, pass 1 uses the station's time for rail → rail, else the defaults in `config/modes.yaml`.
  - Fixture `tt2027_20261214`: 393 of its 583 rail complexes get a time (121 × 2 min, 229 × 4 min, 43 × 5 min). The other 190 are stations abroad. 15 codes in the file are no rail complex there: metro stations (`asdn`, `beurs`, `cpbr`, `vmw`), the heritage railway in South Limburg (`sph`, `spv`, `wij`, `wtm`), event stations (`hry`, `rtst`), transferia (`hrnt`, `ledt`), Maastricht Randwyck (`mtr`; GTFS-NL has Maastricht Brightlands, `mtbl`, which the file also lists) and Dronten and Kampen Zuid (`dron`, `kpnz`), which no train serves in that fixture. [feed 2026-12-15]
  - `changes.dat` is not loaded: GTFS-NL `transfers.txt` carries its rules.
  - The worker, the API, the image build and CI never contact NDOV.
- **Historical KV6/KV15 archives:** available on request, at cost. [primary] <https://govi.nu/faq.html>

## 4. NS Reisinformatie API

The NS portal hides API listings, quotas and OpenAPI definitions behind a login. Facts marked
[primary: live API 2026-12-11] were confirmed with a free key by `make ns-check` and `make
verify-record` (about 60 calls in total). Everything else is [secondary].

Sprinter uses the API server-side only: `POST /api/live` calls the journey endpoint (and
`/api/v2/stations` once a day for the UIC → station code map), `POST /api/coach` calls Virtual
Train (below), and `make ns-check`, `make coach-check` and `make verify-record` call the
endpoints below.

- **Base URL:** `https://gateway.apiportal.ns.nl/reisinformatie-api`, auth header
  `Ocp-Apim-Subscription-Key`. [primary: live API 2026-12-11]
- **Endpoints** that answered HTTP 200 with the free key [primary: live API 2026-12-11]:
  - `/api/v2/departures?station=UT`
  - `/api/v2/journey?train={number}` (optional `dateTime`; without it NS returns today's train)
  - `/api/v3/trips?fromStation=UT&toStation=ASD&dateTime=...` (station codes in upper case)
  - `/api/v2/stations`: 785 stations (397 with `land` = `NL`), with `code`, `UICCode`,
    `EVACode`, `namen.{lang,middel,kort}`, `sporen[].spoorNummer`, `stationType`.
  - Not checked: `/api/v2/arrivals`, `/api/v3/disruptions`. The free key's door-to-door
    restriction (`API_KEY_NOT_ALLOWED_TO_PLAN_DOOR_TO_DOOR`) is [secondary].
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
  - `transferMessages` did not appear in the recorded answers [unverified]. There is no
    minimum-change-time field.
  - `disabledTransportModalities=BUS,TRAM,METRO,FERRY` is accepted (HTTP 200), but its effect is
    unconfirmed: a Schiedam Centrum -> Rotterdam Blaak query returned train-only itineraries with
    and without it. Station-to-station planning appears to be train-only anyway. The baseline
    normaliser drops any itinerary with a non-train public-transport leg regardless.
  - Train numbers match GTFS-NL: all 711 train numbers in the 50 baseline recordings exist in
    fixture `tt2027_20261214` on the same service dates.
- **Rate limit:** responses carry **no rate-limit headers** (only gateway headers: CloudFront
  `x-amz-*`, `x-azure-ref`, `correlation-id`). About 60 calls at >= 1.5 s spacing drew no 429.
  The quota itself is unknown; secondary sources suggest ~300 requests per 5 minutes plus a
  possible daily cap (~5,000). [primary: live API 2026-12-11 for the headers; quota secondary]
- **Terms** (<https://apiportal.ns.nl/voorwaarden>) [primary]:
  - Respect server capacity; NS may cut off access.
  - **No NS logo.**
  - Don't manipulate data so that incorrect information spreads. The app labels its estimates as Sprinter's, not NS information.
- **Composition: NS Virtual Train** [primary: live API 2026-12-15, with the server's key]:
  - `GET https://gateway.apiportal.ns.nl/virtual-train-api/api/v1/trein/{number}/{STATION}?features=zitplaats,platformitems`,
    the same gateway and `Ocp-Apim-Subscription-Key` as Reisinformatie; the station code in upper
    case (the snapshot's IFF codes are lower case). HTTP 200 with the key.
  - Top-level fields: `bron` (`DVS` for today's trains), `ritnummer`, `station`, `type`,
    `vervoerder`, `spoor` (the track), `ingekort`, `lengte` (coaches), `lengteInMeters`,
    `lengteInPixels`, `materieeldelen[]`, `debug`; at some stations also `rijrichting`
    (`RECHTS`/`LINKS`/null), `bakbord` (null seen) and `perronVoorzieningen[]`. The last three
    can be absent altogether.
  - `materieeldelen[]`: `materieelnummer` (the unit's number), `type` (e.g. `VIRMm2 VI`, `ICNG`),
    `faciliteiten`, `breedte` and `hoogte` (pixels), `zitplaatsen` (`zitplaatsEersteKlas`,
    `zitplaatsTweedeKlas`, `klapstoelEersteKlas`, `klapstoelTweedeKlas`, `fietsplekken`),
    `bakken` (one entry per coach) and `afbeelding` (an image URL, which Sprinter never reads).
  - `perronVoorzieningen[]`: `type` (`PERRONLETTER`, `TRAP`, `ROLTRAP`, `LIFT`), `paddingLeft`
    and `width` (pixels) and `description` (a sector letter). Positions are in the train's
    drawing: the train spans 0 to `lengteInPixels`, items may lie beyond it; metres are
    `lengteInMeters / lengteInPixels` per pixel. With `RECHTS` the front of the train is the
    drawing's right end.
  - At one Utrecht Centraal track, the items of a train's answer matched the station map's
    access points of the same kind to within 0–4 m once the drawing was turned the way the train
    travelled.
  - Coverage: a published position (`rijrichting` and items) at 3 of 15 large stations sampled
    (Utrecht Centraal, Eindhoven Centraal and one Schiphol track); elsewhere the composition
    only. Coverage varies by track: one of the Utrecht answers sampled had no position.
  - Date: the endpoint accepts `dateTime` (ISO 8601 with offset; an invalid value answers HTTP
    500, while unknown parameters such as `datum` are ignored). With the current time it answers
    as without the parameter; for the next day it answers from another source (`bron` not
    `DVS`) with `lengteInMeters` 0 and without `spoor` and `vervoerder`. Sprinter therefore asks
    only for trains whose service date is today (Europe/Amsterdam) and sends no date.
  - The order of `materieeldelen` is taken to be the drawing's order, left to right
    [unverified]; it matters only for trains of unequal units with a known drawing direction.
  - Use in Sprinter (decision D30): `POST /api/coach` asks for the trains of each change of an
    opened itinerary, through its own NS budget and an in-memory cache (`docs/security.md`);
    `make coach-check` compares NS's positions with the stop-board rule. Nothing NS returns is
    stored on disk or committed.
- Journey stops expose `plannedStock` / `actualStock` (`trainType`, `numberOfParts`, `trainParts[]`) and `platformFeatures`. [primary: live API 2026-12-11]

## 5. Door closing (NS)

- NS: "De vertrektijd op de borden is niet de tijd tot wanneer u nog in kunt stappen." The whistle means boarding is over. [primary, ns.nl via web.archive.org, 2026-06/07]
- A head conductor puts the whistle at **15–20 s before departure**, with closing taking 5–10 s. [primary, same source]
- The NS door-close lead in `config/modes.yaml` is **20 s** (decision M2).

## 6. Historical delays (Rijden de Treinen)

- **Page:** <https://www.rijdendetreinen.nl/en/open-data/train-archive> [primary]
- **Content:** every train service since 2019 with per-stop arrival and departure delay (minutes), cancellations, and planned vs actual platform.
- **Format:** gzipped CSV per year (~370 MB) or per month (~31 MB). Monthly files appear around the 4th.
- **Licence:** **CC BY 4.0**. Attribution is required in the app and README.
- **Use:** the rail delay and platform-change risk model (decision R1). The worker downloads the three latest complete months (`https://opendata.rijdendetreinen.nl/public/services/services-YYYY-MM.csv.gz`) and refits `delay-model.json` on the 5th of each month; `make delay-model` does the same by hand.
- **Also seen, unofficial:** <https://trein.fwrite.org>, a raw archive of NS DVS/KV6 feeds from 2011 on (CC BY 4.0). A possible metro history source.

## 7. OpenStreetMap

- The only open source of indoor station geometry (GTFS-NL has no pathways).
- **Source:** Geofabrik Netherlands extract, `https://download.geofabrik.de/europe/netherlands/netherlands-latest.osm.pbf`, which redirects to a dated file (`netherlands-261210.osm.pbf` on 2026-12-11). Geofabrik publishes an `.md5` next to it. [primary, 2026-12-11]
- **Download:** `make osm-download` fetches the extract into `data/raw/osm/` (gitignored), checks it against Geofabrik's `.md5`, and records its URL, size, sha256 and the replication timestamp from the PBF header next to it. An interrupted transfer continues from where its `.part` file ends (HTTP range request, up to 5 attempts). Every station artefact copies the sha256 and timestamp (`source_sha256`, `osm_timestamp`). The artefacts in `data/stations/` come from the extract with 1,416,803,195 bytes, sha256 `8b9c2d381089028690cc98dacdacc197d871d32196dbb78cbded603289075740`, replication timestamp `2026-12-14T21:21:21Z`. [feed 2026-12-15]
- **Clipped locally** with pyosmium: everything within 400 m of each target complex's centre or any of its GTFS train, metro and tram platforms. The targets are every complex with two or more platforms, at least one of them a train, metro or tram platform, of the GTFS-NL feed of 2026-12-11 on 14 and 15 December 2026 (`data/fixtures/station-targets/targets.csv`, decisions D29 and D32). The public Overpass API is not used.
- **Tram and light-rail platforms:** OSM tags the platforms of Utrecht's sneltram and of RandstadRail `light_rail=yes` (Utrecht Centraal, Nieuwegein, IJsselstein, Zoetermeer) or `subway=yes` + `tram=yes` (Leidschenveen); GTFS-NL runs those lines as tram (route type 0). Some tram stops shared with buses are tagged as bus platforms only (`highway=platform` without `railway=platform` or `tram=yes`: Amsterdam Mercatorplein, Keizersgracht). [feed 2026-12-17]
- **Stop boards:** NS's stop boards are mapped as nodes `railway=signal` + `railway:signal:stop=NL:304` on the `railway=rail` way of their track, with `railway:signal:stop:carriages` (coach counts: `6`, `4;6`) and `railway:signal:direction` (`forward`/`backward` relative to the way's node order). Track ways may carry `railway:track_ref` (the track number). The station builder reads the boards from the same clips and records them per GTFS rail platform in the station maps (`StationPlatform.stop_boards`, decision D30; method in `docs/station-coverage.md`, "Stop boards"). The 1,102 clips hold 3,418 distinct `NL:304` nodes, 2,629 of them with a coach count. [feed 2026-12-18]
- **Coverage:** `docs/station-coverage.md` gives the method, the plausibility gates and the nationwide summary; `data/stations/coverage.csv` has one row per station, `data/stations/stop-boards.csv` one per stop board. [feed 2026-12-15]
- **Licence:** ODbL 1.0. Show "© OpenStreetMap contributors" with a link to <https://www.openstreetmap.org/copyright>. The station artefacts and tables in `data/stations/`, stop boards included, are a derivative database: each artefact carries this attribution in its `notes`, and they are share-alike if ever published.
