# Deploying behind Nginx Proxy Manager

Sprinter runs as two containers from one image (`compose.yaml`): **api** (FastAPI, the routing
engine and the built PWA) and **worker** (realtime poller every minute, nightly snapshot at 04:30
Amsterdam time, delay-model refit on the 5th of each month at 05:30). Both share the
`sprinter-data` volume. Threat model: `docs/security.md`.

The app needs the api container: it is a thin client of the API, which plans every search,
re-estimates walks in live mode and stores the outcome log. When the API cannot be reached, the
app opens (its shell is cached by the service worker) but cannot search.

## 1. Prepare `.env`

Copy `.env.example` to `.env` next to `compose.yaml` and fill in:

- `NS_API_KEY`: from <https://apiportal.ns.nl>. Without it, `POST /api/live` answers 503.
- `SPRINTER_DEVICE_TOKEN_SHA256`: generate a token on a trusted machine and store only its hash:
  ```sh
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # enter this in the app once
  printf '%s' "<token>" | shasum -a 256                            # put this hex in .env
  ```
  Without a valid 64-character hex digest, every `/api` route answers 503.
- `OVAPI_USER_AGENT_CONTACT`: how OVapi can reach you (an e-mail address or URL). The worker
  does not start without it.
- `SPRINTER_PUBLIC_ORIGIN`: e.g. `https://sprinter.example.org` (exactly what the browser shows).
- `SPRINTER_PROXY_NETWORK`: the Docker network NPM is attached to (`docker network ls`; default
  `npm_default`).
- `SPRINTER_PROXY_IPS`: NPM's address or subnet on that network
  (`docker network inspect <network>`), e.g. `172.18.0.0/16`. It becomes uvicorn's
  `FORWARDED_ALLOW_IPS` (default `127.0.0.1`): only this source may set `X-Forwarded-For`, and
  the API throttles failed logins per client address.
- `SPRINTER_SNAPSHOT_DAYS` (optional): service days per nightly timetable, see "Notes".
- `SPRINTER_IMAGE` (optional): the image to run. Set it to a tag of the image CI publishes to
  GHCR, e.g. `ghcr.io/<owner>/sprinter:sha-1a2b3c4` (see "4. Running the published image").
  Unset, compose runs `sprinter:local`, built from this checkout.

`chmod 600 .env`. It is never copied into the image.

## 2. Start

With `SPRINTER_IMAGE` set to a GHCR tag (log in to GHCR once first, see section 4):

```sh
docker compose pull
docker compose up -d --no-build
docker compose logs -f worker   # first start downloads GTFS-NL and the delay archive
```

`--no-build` makes compose fail when the image cannot be pulled, instead of building this
checkout under the GHCR name. With `SPRINTER_IMAGE` unset, build from this checkout instead:

```sh
docker compose build
docker compose up -d
```

On first start, when there is no current snapshot, the worker builds today's snapshot, and when
there is no delay model it fits one. Until the first snapshot the API answers 503 (error code
`no-data`) on `/api/search`, `/api/reestimate` and `/api/station-options`, and the app says the
server has no timetable yet. Until the first realtime overlay, searches use planned times and
say so. `GET /api/status` reports `engineState`: `no-data`, `loading`, `warming-up`, `ready`
or `failed`. The API looks for a new snapshot every 30 s, so it starts planning within about
30 s of the worker's first build, plus the load and warm-up. Health: `docker compose ps` (the api
container has a healthcheck on `/healthz`; the worker has none).

## Testing locally (before or next to the real deployment)

`compose.local.yaml` layers on `compose.yaml` for a test run on your own machine. It uses the
same image definition, `.env` and hardening, but:

- **publishes the API on `127.0.0.1:8000` only**, so other machines can't reach it (another
  port: `SPRINTER_LOCAL_PORT` in `.env`);
- **needs no Nginx Proxy Manager network**;
- **checks the browser's origin against the address you opened**: `SPRINTER_PUBLIC_ORIGIN` is
  empty, so the API compares the `Origin` header with the `Host` header;
- **runs as project `sprinter-local`**, with its own image tag (`sprinter:local-test`) and data
  volume. A production stack on the same machine is not touched.

```sh
make local-up      # build + start api and worker; open http://localhost:8000
make local-logs    # follow both logs (first start: timetable download + build)
make local-down    # stop; data is kept (make local-down V=1 deletes the local data volume)
```

Enter your device token under **Settings**; the app uses it at once. The worker downloads the
national timetable and the delay archive on first start; until then the app says the server has
no timetable yet.

**Phones:** the local port is not reachable from a phone. Even on a LAN address, a browser only
registers the app's service worker over HTTPS (or on `localhost`), so test on a phone through the
real NPM deployment.

## 3. NPM proxy host

In NPM, *Hosts -> Proxy Hosts -> Add Proxy Host*:

- **Domain names:** `sprinter.example.org`
- **Scheme / Forward hostname / port:** `http` / `sprinter-api-1` (the api container's name on
  the shared network; the compose project is named `sprinter`) / `8000`
- **Block common exploits:** on. **Websockets support:** off (not used).
- **SSL tab:** request a Let's Encrypt certificate; enable **Force SSL**, **HTTP/2** and
  **HSTS** (the app also sends HSTS).
- **Advanced tab:** `client_max_body_size 27m;`. The largest body the API accepts is an outcome
  import of 26 MiB (it checks the limit of each route itself); without this line nginx refuses
  any body over 1 MiB with 413, so importing a larger outcome file fails. Optionally also
  `proxy_hide_header X-Powered-By;`. Keep NPM's access log in mind: journeys never appear in
  URLs, but it records client IPs.

NPM must forward `X-Forwarded-For`.

## 4. Running the published image

CI (`.github/workflows/ci.yml`) publishes the image to `ghcr.io/<owner>/sprinter`, where
`<owner>` is the GitHub account in lower case, for `linux/amd64` and `linux/arm64`, only after
every check and the image's vulnerability scan and smoke test passed:

| Tag | Pushed by | Points to |
|---|---|---|
| `sha-<7 hex>` | each push to `main`, and each manual run of the workflow on `main` | the image of that commit |
| `main` | the same | the newest of those |
| `X.Y.Z` | a pushed git tag `vX.Y.Z` | that release |
| `latest` | a pushed git tag `vX.Y.Z` without a pre-release suffix | the newest release |

Each run's summary (GitHub: *Actions -> ci -> the run*) lists the tags and the image digest; the
run's `image-attestations-<commit>` artifact holds the SBOM and the build provenance. The
package inherits the repository's access: check under the package's settings that its
visibility is private.

**Log in once, on the server.** GHCR accepts a personal access token (classic) for
`docker login`; give it only the `read:packages` scope, which downloads images and reads their
metadata, and an expiry date
([GitHub Docs: Working with the Container registry](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-with-a-personal-access-token-classic)).
A classic token is not limited to one package: it can read every package the account can read.

```sh
docker login ghcr.io -u <github-user>   # paste the token at the prompt, not on the command line
```

Docker stores the token in `~/.docker/config.json` of the user who ran the command, base64
encoded but not encrypted, unless a credential helper is configured. Keep that file mode 600.
When the token expires, pulls fail with `unauthorized`; create a new one and log in again.

**Pin and update.** Set `SPRINTER_IMAGE` in `.env` to a `sha-…` (or `X.Y.Z`) tag, then:

```sh
docker compose images                  # note the tag that runs now: the rollback target
docker compose pull
docker compose up -d --no-build
```

A manual run of the workflow on `main` (*Actions -> ci -> Run workflow*) rebuilds the newest
commit with the Debian security updates of that moment and moves its `sha-…` tag and `main` to
the new image. To run one exact build regardless, pin its digest instead of a tag:
`SPRINTER_IMAGE=ghcr.io/<owner>/sprinter@sha256:<digest from the run summary>`.

**Roll back.** Set `SPRINTER_IMAGE` back to the previous tag and run
`docker compose up -d --no-build`. The `sprinter-data` volume is kept. The outcome log carries a
schema version: an API older than the log's schema answers 503 on `/api/outcomes` and leaves
the file alone. Before an API changes the log to a newer schema, it copies it to
`/data/sprinter.schema<old version>.db` (schema 1: `sprinter.schema1.db`): to a temporary file
in `/data` first, which it flushes to disk, checks (SQLite's integrity check, the old schema
version, the same rows and contents in every table, by count and checksum) and then renames. A
copy that is already there and passes the same checks is kept; an empty, damaged or outdated one
is written again. When no valid copy can be written (a full or read-only volume), the log is not
changed: `/api/outcomes` answers 503, the API tries again after 60 s (doubling up to 30 minutes)
and on a request at most every 10 s, rather than on every request, and searches go on without
calibration until the log can be read again. To roll back across a schema change with a
working log, put that copy in place before starting the older image:

```sh
docker compose stop api
docker compose run --rm --no-deps --entrypoint cp api /data/sprinter.schema1.db /data/sprinter.db
docker compose up -d --no-build
```

The copy holds the log as it was when the newer API first opened it: outcomes logged since are
not in it, and the older API refuses their newer fields on import, while outcomes deleted since
are still in it. Keep an export (`GET /api/outcomes/export`, History's Export JSON) of the newer
log for when the newer image runs again. Once the new version runs well, delete the copy:

```sh
docker compose run --rm --no-deps --entrypoint rm api /data/sprinter.schema1.db
```

**Which image runs.**

```sh
docker compose images                                  # repository and tag per service
docker inspect --format '{{.Image}}' sprinter-api-1    # image ID of the running api container
docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' sprinter-api-1
docker image inspect --format '{{join .RepoDigests "\n"}}' "$(docker inspect --format '{{.Image}}' sprinter-api-1)"
```

The `org.opencontainers.image.revision` label is the git commit the image was built from; the
repo digest matches the digest in the run summary.

## 5. Updating a build from source

With `SPRINTER_IMAGE` unset:

```sh
git pull
docker compose build --pull
docker compose up -d
```

`make image` builds the same image with the Debian security updates of the day
(`SECURITY_UPDATES_STAMP`, see the Dockerfile), and `make scan-image` and `make smoke-image` check
it as CI does.

Data in the `sprinter-data` volume (GTFS download, snapshots, overlay, realtime archive, delay
history, delay model, the outcome log `sprinter.db`) survives updates. To rotate the device token: new token, new hash in
`.env`, `docker compose up -d api`.

## The API's limits and its database

| What | Value | Where it is set |
|---|---|---|
| Request body | 64 KiB for `POST /api/search` and `POST /api/reestimate`; 16 KiB for `POST /api/outcomes` and `PATCH /api/outcomes/{id}`; 26 MiB for `POST /api/outcomes/import`; 4096 bytes for any other request. 413 beyond, by declared `Content-Length` or by the bytes read | `sprinter_api/limits.py` |
| Rate limit | 30 searches and re-estimates per client in any 60 s (429 with `Retry-After`) | `sprinter_api/limits.py` |
| Concurrency | 2 searches or re-estimates at a time; a request waiting more than 5 s for a turn gets 503 (`busy`) | `HostOptions`, `sprinter_api/engine_host.py` |
| Warm-up wait | before the first engine is in service, a search waits up to 20 s, then 503 (`warming-up`, `Retry-After: 5`) | `HostOptions` |
| Data check | snapshot pointer and delay model compared every 30 s | `HostOptions` |
| Learning | the outcome log is fitted again 2 s after the latest change to it or to the learning setting; a changed fit puts a new, warmed-up engine on the same timetable in service, like a reload. A failed fit is tried again after 60 s, doubling up to 30 minutes | `HostOptions.calibration_debounce_s`, `calibration_retry_s`, `calibration_retry_max_s` |
| Search size | window at most 4 hours, at most 5 transfers | `sprinter_contracts/search.py` |
| Profile values | pace on the flat 0.5–8 m/s; stairs up and down 0.1–2 vertical m/s; escalator speed on top of the belt 0–3 m/s; getting off and own reserve 0–120 s; confidence floor 0–1 or none (422 beyond) | `MobilityProfile`, `sprinter_contracts/search.py` |
| Outcome log | at most 20,000 records (409 `outcome-log-full` beyond), the most one export or import file holds. An export at the cap is at most 24.99 MiB (records of the largest allowed size, live context, inbound arrival and personal estimate included; about 11.79 MiB for typical ones), within the import limit | `MAX_RECORDS`, `sprinter_contracts/outcome.py` |
| Memory | `mem_limit: 1g` for the api container | `compose.yaml` |

- **Engine.** The api container loads the current snapshot into memory and runs one warm-up
  search before it plans (numba compiles the search at that point; about 5 s in the container
  on the development machine). While a new snapshot loads, the previous engine keeps
  answering, so for a few seconds after the nightly build the api holds two.
- **Memory.** Measured in the container (cgroup `memory.peak`) with a 5-day snapshot, the
  delay model and a live overlay: 358 MiB with the engine warm and idle; 397 MiB after 40
  searches at the bounds (4-hour window, 5 transfers) with 40 different profiles (the engine
  caches 32); 511 MiB after two such searches running together with an import of 20,000
  records of about 1 KB each (19.04 MiB, records without live context); 552 MiB after exporting
  and listing them; 571 MiB through an engine reload. The 1 GiB limit leaves room for that
  peak. An import of 20,000 records of 1,159 bytes each (22.13 MiB, with live context) was measured
  outside the container only (uvicorn on macOS, no snapshot loaded): importing it, exporting it
  and listing it raised the process's resident memory by at most about 250 MiB over idle; the
  largest records the contract allows (1,309 bytes, 24.99 MiB at the cap) were not measured
  this way. More service days
  (`SPRINTER_SNAPSHOT_DAYS`) make the engine larger; measure again before raising them.
- **Outcome log.** `/data/sprinter.db` is a SQLite file, created with mode 0600 and owned by the
  container user (uid 10001). It also holds the learning setting (table `settings`). Its schema
  version is in `PRAGMA user_version` (2); an older file gains the missing table on first use,
  and an API that finds a newer version than it knows answers 503 on `/api/outcomes` instead of
  changing the file. A migration first writes a checked copy, `sprinter.schema<old version>.db`
  (see "Roll back" above), which keeps outcomes deleted later until it is deleted.
  It is backed up with the volume; `GET /api/outcomes/export` returns its records in the
  app's export format.

## Notes

- Neither container publishes a host port; only NPM reaches the API over the proxy network.
- The root filesystem is read-only; everything the services write goes to `/data` or `/tmp`.
  numba keeps its compiled code in memory only, so the API needs no writable cache directory.
- The nightly timetable covers `SPRINTER_SNAPSHOT_DAYS` service days from today (default 5,
  1–14). More days let you plan further ahead, and make each snapshot (and the api container's
  engine) larger. The day count is part of the snapshot id, so a changed setting takes
  effect at the next nightly run. A restart builds a snapshot only when there is no current one.
- `compose.yaml` limits the worker to 3 GB of memory (`mem_limit: 3g`), for the nightly
  snapshot build and the monthly refit.
- The worker keeps the current snapshot and the most recent previous one; older snapshots are
  deleted after each nightly build.
- Station maps (`data/stations/stoparea_*.json`, built from OSM with `make stations` and reviewed
  in git) are copied into the image at `/app/stations`, and `SPRINTER_STATIONS_DIR` points
  there. After changing them, rebuild the image. To serve station maps from the volume, set
  `SPRINTER_STATIONS_DIR` to a directory under `/data`.
