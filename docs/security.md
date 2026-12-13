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
| Outcome log (logged transfers) | `/data/sprinter.db` (SQLite, mode 0600), written through `/api/outcomes`. Before a schema migration, a copy of the older file, `/data/sprinter.schema<version>.db` (mode 0600): the outcome log as it was before the migration, including outcomes deleted since. The app lists and edits it through the API and keeps no copy (outcomes an earlier app version stored on the phone stay there until the app has moved them to the server). | Personal: which trains you took, where and when. |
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
  changes cost one fit, not one each; a failed fit is retried after 60 s, doubling up to 30
  minutes, never in a loop. When the outcome database itself cannot be opened, migrated or backed
  up, the store answers 503 at once for 60 s (doubling up to 30 minutes); a request may try once
  early, at most every 10 s. Records cannot drive the fit to numbers that are not finite: every
  number of seconds in a record lies within one day, impossible outcomes are left out, the fit
  works in log space, and a state that is not finite or not within its bounds is refused, so
  the engine plans without it and `GET /api/calibration` shows the model as it is.
- **Path traversal.** The API's only path parameter is an outcome id, which must match
  `^[A-Za-z0-9_-]{1,64}$`. The app's files are served by Starlette's `StaticFiles` from
  `SPRINTER_STATIC_DIR`.
- **Oversized requests.** Each method and route has a body limit: 64 KiB for
  `POST /api/search` and `POST /api/reestimate`, 16 KiB for `POST /api/outcomes` and
  `PATCH /api/outcomes/{id}`, 26 MiB for `POST /api/outcomes/import`, 4096 bytes for every
  other request. A `Content-Length` above the limit gets 413 before the body is read. The guard
  also counts the bytes the app actually reads, whatever the headers say (a chunked body
  included), and the read that passes the limit ends the request with 413.
- **CPU exhaustion.** Search and re-estimate are rate-limited per client (the address after
  the trusted proxy): 30 requests in any 60 s, then 429 with `Retry-After`. At most two run at
  a time; a request that waits more than 5 s for a turn gets 503 (`busy`). A search covers at
  most a 4-hour window and 5 transfers. The outcome log holds at most 20,000 records, the most
  an export or import file holds; an export at that cap stays within the import limit (24.99
  MiB for records of the largest allowed size), so every export can be imported again. Every
  number of seconds in a record lies within one day either way (`DAY_S`).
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
  (`secure_delete`) in `sprinter.db`, but not in a migration copy
  (`sprinter.schema<version>.db`): it holds the outcome log as it was before the migration,
  including outcomes deleted since, until it is deleted by hand. Delete it once the new version
  runs well (`docs/deploy.md`).
- NPM terminates TLS; traffic between NPM and the API on the Docker network is plain HTTP.
- The NS quota is not published; a bug that loops on `/api/live` is bounded by the 15 s cache
  per train, and there is no global request budget.
- Dependencies, base images, CI tools and the published image are scanned on each push and
  weekly; the residual risks of that pipeline are listed under "Supply chain and CI".

## Supply chain and CI

GitHub Actions runs two workflows. Every job runs on a GitHub-hosted runner and uses no
repository secret: the only credential is the job's `GITHUB_TOKEN`.

**`ci.yml`**: on every pull request, every push to `main` or of a `v*` tag, and manual runs.

| Job | Checks | Fails on |
|---|---|---|
| `python` | ruff (with the bandit `S` rules: the Python SAST), mypy, codegen, tests, `make audit-py` (pip-audit of `uv.lock`, hash-checked) | any finding; any known vulnerability |
| `web` | eslint, prettier, tsc, codegen, vitest, `make audit-web` (npm audit) | any finding; a high or critical advisory |
| `verify` | `make verify` | a failing case |
| `e2e` | `make e2e` (Playwright, Chromium) | a failing test |
| `secret scan` | gitleaks over the commits of the push or pull request (`scripts/secrets-scan.sh`) | any finding |
| `lint CI and infrastructure` | `scripts/lint-ci.sh`: actionlint (with shellcheck on `run:` blocks), zizmor (with its online audits), hadolint, shellcheck | any finding |
| `SAST (TypeScript)` | `scripts/sast-web.sh`: the Semgrep security rules for JavaScript, TypeScript and HTML, over `web/` except tests | any finding |
| `container image` | needs all of the above. Builds `linux/amd64`, scans it with Trivy (`scripts/scan-image.sh`), runs `scripts/smoke-image.sh`; for `main` and `v*` tags then builds `linux/amd64` and `linux/arm64` and pushes to GHCR (`docs/deploy.md`, section 4) | a HIGH or CRITICAL vulnerability with a fix; a failed smoke check |

**`weekly-scan.yml`**: Mondays at 05:23 UTC, and manual runs. `make audit`, Trivy on the `main`
image in GHCR for both platforms, and gitleaks over the full history. GitHub e-mails a failed
scheduled run to the person who last changed its cron line, when e-mail is on for Actions in
that person's notification settings. A Trivy failure here usually means Debian published fixes
after the last build: a manual run of `ci.yml` on `main` rebuilds with them.

How the pipeline meets the controls:

- **Controls that cannot be skipped.** Only the `container image` job publishes, and it starts
  only when every other job passed; its own scan and smoke test come before the push. Making the
  checks also block merges into `main` needs branch protection (checklist below).
- **Least privilege.** `permissions: {}` at the top of each workflow; each job asks for
  `contents: read`, plus `packages: write` for the `container image` job and `packages: read`
  for the weekly image scan. Checkouts keep no credentials (`persist-credentials: false`). No
  `pull_request_target`. Event data reaches `run:` blocks only through environment variables.
  Every job has a timeout. Only pull-request runs cancel their predecessor.
- **Pinned inputs.** Actions by full commit SHA (with the version as a comment); base images,
  CI tool images (`scripts/tools.Dockerfile`), and the QEMU and BuildKit images of the image
  build by tag and digest; Python and npm dependencies by lockfile. Dependabot proposes updates
  weekly for all of these (`.github/dependabot.yml`). Two pins are updated by hand: the pip-audit
  version (`PIP_AUDIT_VERSION`, `Makefile`) and the Semgrep rules commit (`RULES_COMMIT`,
  `scripts/sast-web.sh`). In CI, `npm ci` runs no install scripts.
- **Tools in containers.** Each tool runs with a read-only root filesystem, no capabilities and
  the caller's uid, and sees only the files it checks. gitleaks, Semgrep, hadolint, shellcheck
  and actionlint run without network; gitleaks reads the git object store only, never the
  working tree (which holds `.env`). Semgrep runs with `--metrics=off`: no code leaves the
  runner. The Semgrep rules (Semgrep Rules License v1.0: internal use, no redistribution) are
  fetched by commit at run time, not copied into the repository. zizmor and Trivy need network:
  zizmor queries GitHub about the pinned actions, Trivy downloads its vulnerability database.
- **Caches.** Releases (`v*` tags) build without any cache. Pushes to `main` write the image
  layer cache; pull requests and later `main` runs read it. CI keeps no npm cache.
- **Integrity and traceability.** The image carries OCI labels (source repository, commit,
  creation time, version), a BuildKit provenance attestation (`mode=max`) and an SBOM
  attestation, stored with it in GHCR. The SBOM and provenance are also kept as the run's
  `image-attestations-<commit>` artifact (90 days), and the run summary records the digest and
  tags. The runtime stage applies the Debian security updates available at build time, so two
  builds of one commit can differ in OS package versions; the SBOM records them.
- **Rollback.** Images are tagged per commit (`sha-…`) and per release; `docs/deploy.md`
  section 4 pins and rolls back by tag or digest.
- **Findings.** Code scanning (SARIF upload) needs GitHub Code Security on a private repository,
  so findings appear in the job log, and the Trivy, Semgrep and (on failure) the redacted
  gitleaks reports are run artifacts (30 days).
- **Accepting a residual risk.** A vulnerability goes into `.trivyignore` with the reason, who
  accepted it and an expiry date (`exp:`), after which it fails again. A false-positive secret
  gets an allowlist entry in `.gitleaks.toml` that names the file and the value pattern. A
  Semgrep finding is fixed, or marked `// nosemgrep: <rule-id>` with the reason on the same line.
- **Locally.** `make lint-ci`, `make secrets-scan` (full history), `make sast-web`, `make audit`,
  `make image`, `make scan-image` and `make smoke-image` run the same scripts with the same pinned
  images; they need Docker.

### Repository settings

GitHub settings that complete the pipeline; *paid* marks those a private repository on a
personal GitHub Free account does not have.

- [ ] **Dependabot alerts** and **Dependabot security updates** (*Settings -> Advanced Security*).
  Security updates cover uv, npm and Actions; the docker images get the weekly version updates.
- [ ] **Two-factor authentication** on every account with write access (account *Settings ->
  Password and authentication*).
- [ ] **Actions permissions** (*Settings -> Actions -> General*): allow only the actions in use
  (`actions/*`, `docker/*`, `astral-sh/setup-uv`); tick *Require actions to be pinned to a
  full-length commit SHA*; workflow permissions *Read repository contents and packages
  permissions*; leave *Allow GitHub Actions to create and approve pull requests* off.
- [ ] **Branch protection or a ruleset on `main`** (*paid*: GitHub Pro or Team for a private
  repository): pull requests required, the `ci` jobs above as required status checks, no force
  pushes or deletion.
- [ ] **Secret scanning push protection** (*paid*: GitHub Secret Protection, sold for
  organisation accounts on Team or Enterprise). Without it, the secret scan in CI and `make
  secrets-scan` find a secret after it is pushed, so it must then be rotated.
- [ ] **E-mail for failed workflows** (account *Settings -> Notifications -> Actions*), for the
  weekly scan.
- [ ] **Package visibility**: the `sprinter` package in GHCR is private.

### Residual risks of the pipeline

- The image is not signed. Keyless signing with cosign (Sigstore) records the repository's
  identity in a public transparency log; signing with a key pair kept as a repository secret
  avoids that. Either is an option; the provenance and SBOM attestations show what was built
  but are not a signature.
- Without branch protection, a direct push to `main` is not blocked by failing checks; the
  image of that commit is not published.
- A classic token with `read:packages` on the server can read every package the account can.
- A vulnerability published between pushes stays unnoticed until the next weekly scan, at most
  a week.
- An action's commit SHA fixes its code, but not the tools it downloads at run time; the tool
  images this pipeline runs are pinned by digest for that reason.
