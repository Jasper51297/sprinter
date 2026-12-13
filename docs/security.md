# Security (threat model, short)

Sprinter's server is a single-user, self-hosted service that is **reachable from the
internet** through Nginx Proxy Manager (NPM). It holds one valuable secret (the NS API key), plans
the journeys it is asked for, and stores one personal dataset: the outcome log. Decisions
D3/D4/D16 and CLAUDE.md rules 4, 9 and 10 set the frame.

## Assets

| Asset | Where | Why it matters |
|---|---|---|
| NS API key | server `.env` only | Abuse burns the quota or gets the key revoked (NS terms). |
| Device-token hash | server `.env` | Gate to every `/api` route. Only the SHA-256 is stored. |
| OVapi contact string | server `.env` | Identifies the operator to OVapi; not secret, but personal. |
| Timetable, overlay, realtime archive, delay model | `/data` volume | Public data; integrity matters (wrong data = wrong bets). |
| Station maps | image (`/app/stations`) | Public data, reviewed in git. |
| Outcome log (logged transfers) | `/data/sprinter.db` (SQLite, mode 0600), written through `/api/outcomes`. The app lists and edits it through the API and keeps no copy (outcomes an earlier app version stored on the phone stay there until the app has moved them to the server). | Personal: which trains you took, where and when. |
| Learning setting | the same database, table `settings` (key `calibration`): learning on or off, and the time from which outcomes count. Written through `PUT /api/calibration/settings`. | Says little by itself; it travels with the outcome log. |
| What was learned | the API process's memory only: speed factors, corrections per platform pair and time bucket, and the history per station and pair, recomputed from the outcome log. Served by `GET /api/calibration`. | Derived from the outcome log: it shows which stations and platforms you use. |
| Journeys asked for | request bodies of `/api/search` and `/api/reestimate`, in memory while planning | Personal; not stored and not logged. |
| Mobility profiles, device token, latest search result | the phone (IndexedDB); profiles are sent with each search and re-estimate, the token with every `/api` request | The token is the only credential; the latest search shows where you travel. |

## Threats and mitigations

- **Unauthenticated use of the API / NS quota.** Every `/api` request needs
  `Authorization: Bearer <device token>`; the server hashes it and compares digests with
  `hmac.compare_digest`. The check runs in the outermost middleware (`sprinter_api/guard.py`),
  before routing and before a single body byte is read, so an unauthenticated or locked-out
  request costs neither parsing nor memory. Five failures from one client within 10 minutes lock that client out
  for 15 minutes (429 with `Retry-After`). Without a valid configured hash the API answers 503
  to everything (fail closed). `/api/live` is cached for 15 s per train and makes one NS call at
  a time, so even a valid client cannot hammer NS.
- **Token brute force.** Tokens generated as documented (`secrets.token_urlsafe(32)`) are
  256-bit random, so guessing is infeasible; throttling keeps noise and CPU down. The per-client
  key is the address uvicorn derives from `X-Forwarded-For`, trusted **only** from
  `FORWARDED_ALLOW_IPS` (NPM). If that is misconfigured, all clients share NPM's address and a
  lockout hits everyone: safe, but annoying.
- **Cross-site use from a browser.** No CORS headers at all. An `/api` request that the browser
  marks `Sec-Fetch-Site: cross-site`, or whose `Origin` is not `SPRINTER_PUBLIC_ORIGIN` (with
  that setting empty: not the request's own `Host`), gets 403. The token is a bearer header,
  not a cookie, so CSRF does not apply.
- **XSS / injection in the PWA.** Every response carries a strict CSP (`default-src 'self'`, no
  inline script or style, `object-src 'none'`, `base-uri 'none'`, `frame-ancestors 'none'`),
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  a `Permissions-Policy` that turns off geolocation, camera, microphone, payment and USB,
  COOP/CORP same-origin, and HSTS. The API answers JSON only; inputs are validated by
  the pydantic contracts (unknown fields rejected; JSON numbers only, within ranges: a profile's
  speeds and times have physically sensible bounds, so extreme values never reach the engine).
  A 422 names the failing fields by their schema names; the path is cut at the first segment
  the schema does not define, so neither submitted values nor caller-chosen keys are echoed.
- **SQL injection.** The outcome store uses parameterised statements only; record contents
  are validated by the `OutcomeRecord` contract before they reach it: record ids of 1–64
  characters `A–Z a–z 0–9 _ -` (so every stored id can be addressed in a URL), station,
  platform and trip ids of 1–64 characters from a fixed ASCII set, display names of at most 60
  characters without control characters, finite JSON numbers, known enums and breakdown terms.
- **The learning routes.** `GET /api/calibration` and `GET`/`PUT /api/calibration/settings`
  sit behind the same device token, origin check and lockout as every `/api` route. The setting
  is a `CalibrationSettings` contract (a JSON boolean and an epoch or null, unknown fields
  refused) within the 4096-byte body limit; it is stored with a parameterised statement. A
  change starts a fit in the background after a 2 s pause, at most one at a time, so repeated
  changes cost one fit, not one each.
- **Path traversal.** The API's only path parameter is an outcome id, which must match
  `^[A-Za-z0-9_-]{1,64}$`. The app's files are served by Starlette's `StaticFiles` from
  `SPRINTER_STATIC_DIR`.
- **Oversized requests.** Each method and route has a body limit: 64 KiB for
  `POST /api/search` and `POST /api/reestimate`, 16 KiB for `POST /api/outcomes` and
  `PATCH /api/outcomes/{id}`, 23 MiB for `POST /api/outcomes/import`, 4096 bytes for every
  other request. A `Content-Length` above the limit gets 413 before the body is read. The guard
  also counts the bytes the app actually reads, whatever the headers say (a chunked body
  included), and the read that passes the limit ends the request with 413.
- **CPU exhaustion.** Search and re-estimate are rate-limited per client (the address after
  the trusted proxy): 30 requests in any 60 s, then 429 with `Retry-After`. At most two run at
  a time; a request that waits more than 5 s for a turn gets 503 (`busy`). A search covers at
  most a 4-hour window and 5 transfers. The outcome log holds at most 20,000 records, the most
  an export or import file holds; an export at that cap stays within the import limit (22.13
  MiB for records of the largest allowed size), so every export can be imported again.
- **Memory.** `compose.yaml` limits the api container to 1 GiB (`mem_limit`); the measured
  peak is 571 MiB (`docs/deploy.md`).
- **Secret leakage.** Secrets live only in `.env` (gitignored, `.dockerignore`d, never in the
  image), are `SecretStr` in code, and are never logged or sent to the client. Nothing reaches
  a `VITE_*` variable. `make ns-check` prints HTTP statuses, header names, rate-limit header
  values and JSON field names only.
- **Container escape / tampering.** Non-root user (uid 10001), read-only root filesystem,
  all capabilities dropped, `no-new-privileges`, base images pinned by digest, dependencies
  locked (`uv.lock`, `package-lock.json`), npm install scripts disabled in the image build.
  Only the API joins NPM's network; nothing publishes a host port.
- **Upstream etiquette as a security property.** OVapi: <= 1 request per feed per minute,
  conditional GET, User-Agent with contact, backoff on 429 (`Retry-After`, otherwise from 2 up
  to 30 minutes). NS: server-side only; on 429 the client waits for `Retry-After` and retries a
  bounded number of times. Being cut off by an upstream is a denial of service on ourselves.

## Logging and privacy

- Logs are technical only: method, **route template** (`/api/outcomes/{outcome_id}`, never the
  id itself), status, duration; upstream path and status. Never request
  bodies, query strings, tokens or keys. An error no route handles becomes a 500 `ApiError`
  (`{"detail": "internal error", "code": "failed"}`); the log line names the exception class
  and the route template only, with no traceback, because exception messages (pydantic's
  included) can hold stations, trips or record contents. No exception reaches uvicorn, so it
  logs none either. Errors in the engine or the outcome store are logged the same way.
- uvicorn's access log is off (it would log query strings), and the `httpx`, `httpcore` and
  `uvicorn.access` loggers are capped at WARNING because httpx logs full upstream URLs (NS
  query strings name trains and dates).
- Anything that identifies a journey travels in a POST body (`/api/search`,
  `/api/reestimate`, `/api/live`, `/api/outcomes`), never in a URL, so it does not show up in
  NPM's access log either. The fit logs counts only (outcomes used of outcomes stored, learning
  on or off) and the class of an error, never stations, platforms or trips. The only identifier in a URL is an outcome record's random id
  (`PATCH`/`DELETE /api/outcomes/{id}`).
- The server keeps search requests and results in memory only while answering. Every `/api`
  answer without its own caching rule carries `Cache-Control: no-store`.
- The realtime overlay, the timetable snapshot, the station maps and the delay model stay on the
  server: the API plans with them and sends only results, names for the indices a result uses,
  and the realtime status of each search (live data and its age, or why planned times were used).
- The app sends nothing without a device token, and asks for `/api/status` before anything
  else. Nothing refused with a 401, a 403 or a lockout is tried again automatically: coming back
  online does not ask again, live mode stops polling, and a refused re-estimate is not repeated.
  The app asks again when a token is saved or you press "Try again", so a wrong token costs one
  failed attempt per start or retry, not one per route.
- Container logs rotate (10 MB x 3). The realtime archive holds public transit data only.

## Residual risks

- A stolen phone (or token) grants API access until the hash in `.env` is replaced, including
  reading, exporting and deleting the outcome log. Rotate by generating a new token, updating
  the hash and restarting the API.
- The outcome log is not encrypted at rest: anyone who can read the `sprinter-data` volume
  (or a backup of it) can read `sprinter.db`. Deleted records are overwritten
  (`secure_delete`).
- NPM terminates TLS; traffic between NPM and the API on the Docker network is plain HTTP.
- The NS quota is not published; a bug that loops on `/api/live` is bounded by the 15 s cache
  per train, and there is no global request budget.
- Dependabot proposes updates for the uv, npm and GitHub Actions dependencies, and CI audits the
  Python (`pip-audit`) and npm (`npm audit`) dependencies. The pinned base images are not
  covered by Dependabot, and CI does not scan the built image.
