# Deploying behind Nginx Proxy Manager

Sprinter runs as two containers from one image (`compose.yaml`): **api** (FastAPI, the routing
engine and the built PWA) and **worker** (realtime poller every minute, nightly snapshot at 04:30
Amsterdam time, delay-model refits on the 5th of each month at 05:30). Both share the
`sprinter-data` volume. Threat model: `docs/security.md`.

The app needs the api container: it is a thin client of the API, which signs people in, plans
every search, re-estimates walks in live mode and stores each account's outcome log and
profiles. When the API cannot be reached, the app opens (its shell is cached by the service
worker) but cannot search.

## 1. Prepare `.env`

Copy `.env.example` to `.env` next to `compose.yaml` and fill in:

- `NS_API_KEY`: from <https://apiportal.ns.nl>. It enables live mode (`POST /api/live`) and
  coach advice, which coach to ride in (`POST /api/coach`, NS Virtual Train on the same key);
  without it both answer 503 and the app shows neither: every estimate then assumes the best
  door.
- `SPRINTER_DEVICE_TOKEN_SHA256`: the device token claims the first admin account (section
  "First admin account"); nothing else accepts it. Generate a token on a trusted machine and
  store only its hash:
  ```sh
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # enter this in the app's claim
  printf '%s' "<token>" | shasum -a 256                            # put this hex in .env
  ```
  Without a valid 64-character hex digest the claim answers 503, and while no admin account
  exists nobody can sign up. Once the admin account exists the server refuses the token; remove
  the line then.
- `OVAPI_USER_AGENT_CONTACT`: how OVapi can reach you (an e-mail address or URL). The worker
  does not start without it.
- `SPRINTER_PUBLIC_ORIGIN`: the exact public URL the browser shows, scheme and host (and port,
  when it is not the default), without a path: e.g. `https://sprinter.example.org`. Passkeys are
  bound to it: their RP ID is its host name, and a passkey only signs in on the origin it was
  registered on. Changing the host later leaves every passkey unusable; accounts then sign in
  with a recovery code and register a new passkey. The same-origin check compares browsers'
  `Origin` headers with it.
- `SPRINTER_PROXY_NETWORK`: the Docker network NPM is attached to (`docker network ls`; default
  `npm_default`).
- `SPRINTER_PROXY_IPS`: NPM's address or subnet on that network
  (`docker network inspect <network>`), e.g. `172.18.0.0/16`. **It must name the proxy**: it
  becomes uvicorn's `FORWARDED_ALLOW_IPS` (default `127.0.0.1`), and only that source may set
  `X-Forwarded-For`. The API counts sign-ups, failed sign-ins, recovery attempts and searches
  per client address (an IPv6 client per /64). With NPM in its own container, as here, the
  default `127.0.0.1` does not name it: every client then shares NPM's address, and every
  per-address limit becomes one limit for everybody. The API logs a warning once when
  `X-Forwarded-For` arrives from a peer uvicorn does not trust.
- `SPRINTER_SNAPSHOT_DAYS` (optional): service days per nightly timetable, see "Notes".
- The privacy notice's texts: `SPRINTER_OPERATOR_NAME`, `SPRINTER_OPERATOR_CONTACT`,
  `SPRINTER_BACKUP_RETENTION`, `SPRINTER_PROXY_LOGS`, each with an optional `_NL` variant, see
  "First admin account".
- Accounts and limits (optional; the defaults in brackets):
  - `SPRINTER_INACTIVE_DAYS` (548): accounts not used for this many days are deleted (30–3650).
    The privacy notice states it.
  - `SPRINTER_AUDIT_DAYS` (365): how long audit entries are kept (7–3650).
  - `SPRINTER_SIGN_UP_MODE` (`open`), `SPRINTER_SIGN_UPS_PER_ADDRESS_HOUR` (3),
    `SPRINTER_SIGN_UPS_PER_DAY` (20), `SPRINTER_MAX_ACCOUNTS` (200): the sign-up mode and caps
    until an admin sets them in the app (the app's values, stored in the database, win).
  - `SPRINTER_SEARCHES_PER_ACCOUNT_MINUTE` (30), `SPRINTER_SEARCHES_PER_ADDRESS_MINUTE` (60):
    searches, re-estimates and coach advice.
  - `SPRINTER_LIVE_PER_ACCOUNT_MINUTE` (12): `POST /api/live` per account (the app asks every
    15 s in live mode). `SPRINTER_LIVE_NS_CALLS_PER_MINUTE` (60): calls to NS behind it, all
    accounts together, and `SPRINTER_LIVE_NS_CALLS_PER_ACCOUNT_MINUTE` (10) of those for one
    account; once 75 % of the server's minute is spent, only accounts that made fewer than 3
    calls within the minute get another. Cached answers do not count.
  - `SPRINTER_COACH_NS_CALLS_PER_MINUTE` (30) and `SPRINTER_COACH_NS_CALLS_PER_ACCOUNT_MINUTE`
    (12): calls to NS Virtual Train behind `POST /api/coach` (two per change of an opened
    itinerary, each answer kept 120 s), with the same fair share as live data. Live data and
    coach advice use the one NS key, so their budgets add up.
  - `SPRINTER_IMPORTS_PER_ACCOUNT_HOUR` (3): outcome imports.
  - `SPRINTER_WRITES_PER_ACCOUNT_MINUTE` (60): changes to outcomes, the learning setting and
    profiles. `SPRINTER_READS_PER_ACCOUNT_MINUTE` (120): outcome pages, status, the calibration
    view and the account's events. `SPRINTER_EXPORTS_PER_ACCOUNT_HOUR` (3).
  - `SPRINTER_MAX_DATABASE_MB` (4096): above this size of `sprinter.db`, outcome writes answer
    507 `storage-full`.
  - `SPRINTER_CALIBRATED_ENGINES` (4, 1–32): engines built with an account's calibration kept in
    memory for the accounts that searched most recently (see "The API's limits and its
    database").
- `SPRINTER_IMAGE` (optional): the image to run. Set it to a tag of the image CI publishes to
  GHCR, e.g. `ghcr.io/<owner>/sprinter:sha-1a2b3c4` (see "4. Running the published image").
  Unset, compose runs `sprinter:local`, built from this checkout.

`chmod 600 .env`. It is never copied into the image.

## First admin account

No one can sign up until an admin account exists. The first one is *claimed* in the app with
the device token (`POST /api/auth/claim/options` and `…/finish`): pick a username and register
a passkey. A phone the single-user app was used on finds the token it stored; on any other
device, type it in ("Create your admin account"). The answer holds 8 recovery codes, shown once; keep them somewhere safe. The claim works only
while no admin account exists; afterwards the server refuses the device token on every route.
Then remove `SPRINTER_DEVICE_TOKEN_SHA256` from `.env` and restart the api:

```sh
docker compose up -d api
```

The claimed account takes over the outcome log and the learning setting the server held before
accounts existed.

The privacy notice in the app names the operator, how to reach them, how long backups are kept
and what the proxy logs. Set these in `.env` before others sign up: `SPRINTER_OPERATOR_NAME`,
`SPRINTER_OPERATOR_CONTACT`, `SPRINTER_BACKUP_RETENTION` and `SPRINTER_PROXY_LOGS`, each used in
both languages, with an optional `_NL` variant for Dutch (`.env.example`). The api reads them at
start and serves them in `GET /api/auth/state`; an unset text shows as a placeholder in square
brackets, and an invalid one (not plain text, or longer than 120 characters for the name and 200
for the others) stops the api and the worker with the variable's name in their logs.

From the admin screen the admin chooses the sign-up mode (`open`, `invite`, `closed`) and caps,
issues invite and recovery links, and manages accounts; admin actions need a passkey check within
the last 5 minutes.

### Upgrading from the single-user version

1. Deploy the new image (section 2 or 4). On first use, the API migrates `/data/sprinter.db` to
   the current schema (4) and first writes a checked copy of the old file,
   `/data/sprinter.schema2.db` (see "Roll back"). Outcomes and the learning setting stay in the database, belonging to no
   account yet.
2. On the phone that holds the device token, claim the admin account in the app. The claim gives
   the stored outcomes and learning setting to the new admin account, and stores the profiles
   the phone sends with it (the ones edited there).
3. Remove `SPRINTER_DEVICE_TOKEN_SHA256` from `.env` and restart the api, as above.
4. Once the new version runs well, delete `sprinter.schema2.db` (see "Roll back"): it still holds
   the outcome log as it was before the upgrade.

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
there is no delay model it fits one. When there is no metro, tram and bus delay model
(`models/line-delay-model.arrow`) it fits that one in the background, while polling goes on
(see "Delay history of metro, tram and bus" below). Until the first snapshot the API answers 503 (error code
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
  empty, so the API compares the `Origin` header with the `Host` header, and gives passkeys the
  RP ID `localhost` (open `http://localhost:8000`, not `127.0.0.1`: the passkey routes answer
  503 on any other host without `SPRINTER_PUBLIC_ORIGIN`);
- **runs as project `sprinter-local`**, with its own image tag (`sprinter:local-test`) and data
  volume. A production stack on the same machine is not touched.

```sh
make local-up      # build + start api and worker; open http://localhost:8000
make local-logs    # follow both logs (first start: timetable download + build)
make local-down    # stop; data is kept (make local-down V=1 deletes the local data volume)
```

Claim the first admin account with your device token (section "First admin account"). The
session cookie is `Secure` and passkeys need a secure context: use a browser that treats
`http://localhost` as secure for both (Chromium-based browsers and Firefox do). The local data
volume has its own database, so the local stack has its own accounts. The worker downloads the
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

The API relies on NPM buffering its responses (nginx's `proxy_buffering on`, NPM's default; do
not add `proxy_buffering off;` in the Advanced tab). An export streams from the API into NPM's
buffers at once, so the server's one export slot is free again whatever the client's speed;
without buffering, a slow download holds that slot until it ends.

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
`/data/sprinter.schema<N>.db`, where `<N>` is the old schema version (`sprinter.schema2.db` from
the single-user version, `sprinter.schema3.db` from accounts before favourites): to a temporary file
in `/data` first, which it flushes to disk, checks (SQLite's integrity check, the old schema
version, the same rows and contents in every table, by count and checksum) and then renames. A
copy that is already there and passes the same checks is kept; an empty, damaged or outdated one
is written again. When no valid copy can be written (a full or read-only volume), the log is not
changed: `/api/outcomes` answers 503, the API tries again after 60 s (doubling up to 30 minutes)
and on a request at most every 10 s, rather than on every request, and searches go on without
calibration until the log can be read again.

*From schema 4 to schema 3* (favourites and the onboarding setting to accounts without them),
roll back in place and keep the database as it is. The schema 3 API reads a schema 4 file whose
version says 3: it leaves the favourites table and the accounts' `onboarded` column alone (an
account it deletes takes its favourites with it), and the next schema 4 API migrates the file
again. With the api stopped, set the version, then start the older image:

```sh
docker compose stop api
docker compose run --rm --no-deps --entrypoint python api -c \
  "import sqlite3; c = sqlite3.connect('/data/sprinter.db'); c.execute('PRAGMA user_version = 3'); c.commit()"
# SPRINTER_IMAGE=<the schema 3 image> in .env
docker compose up -d --no-build
```

*Across other schema changes* (schema 3 to the single-user schema 2), put the copy in place
before starting the older image (`<N>`: the older version):

```sh
docker compose stop api
docker compose run --rm --no-deps --entrypoint cp api /data/sprinter.schema<N>.db /data/sprinter.db
docker compose up -d --no-build
```

The copy holds the database as it was when the newer API first opened it, and putting it back
undoes everything since. Outcomes logged since are not in it (the older API refuses their newer
fields on import), and outcomes deleted since are still in it. Sessions that ended work again,
removed passkeys and used recovery codes return, accounts disabled or demoted since are
restored, and deleted accounts come back. So after putting a copy back, end every session (each
person signs in again) and delete again the accounts that were deleted:

```sh
docker compose run --rm --no-deps --entrypoint python api -c \
  "import sqlite3; c = sqlite3.connect('/data/sprinter.db'); c.execute('DELETE FROM sessions'); c.commit()"
```

Rolling back from accounts (schema 3) to the single-user version (schema 2) loses every account
and everything logged since; the older API refuses the schema 3 file. Keep an export (`GET
/api/outcomes/export`, History's Export JSON) of the newer log for when the newer image runs
again. Once the new version runs well, delete the copy: it holds session hashes, passkeys,
recovery codes and deleted accounts.

```sh
docker compose run --rm --no-deps --entrypoint rm api /data/sprinter.schema<N>.db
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

Data in the `sprinter-data` volume (GTFS download, snapshots, overlay, realtime archive with its
day summaries, delay history, both delay models, the database `sprinter.db` with the accounts
and their outcome logs) survives updates.

## Delay history of metro, tram and bus

A change after a metro, tram or bus gets a chance only from that line's own delay history,
which each server fits from its own realtime archive (decision R5, `docs/risk-model.md`). On a
new server every such change is unknown at first.

- **Recording.** The worker archives OVapi's realtime feeds from its first poll. Every night,
  after compacting the archive (04:30), it writes a summary of each of the last 56 service days
  that has none or whose archive files changed since, one day at a time, with the GTFS feed it
  downloaded that night.
- **Fitting.** On the 5th of each month at 05:30, after the rail model, the worker fits
  `models/line-delay-model.arrow` from the summaries of the 56 service days before that day,
  and on start when the file is missing (in the background). A line gets a chance only once
  its arrivals in the archive span at least 28 days, and only at a level (stop and time of day,
  stop, time of day, the whole line) with at least 30 arrivals. So a line becomes known at the
  first monthly fit after the archive holds 4 weeks of it, at most about 9 weeks after the
  worker started recording; a line that stops running drops out once its 56 days pass.
- **One heavy job at a time.** The memory-heavy parts of the worker's jobs (the snapshot
  build, archive compaction and the line delay summaries, the rail and line delay fits) and a
  fit started by hand hold one lock, `/data/runtime/.heavy-jobs.lock` (`fcntl.flock`, so it
  holds across processes, and the kernel drops it with a process that dies): one waits for the
  other, so their memory peaks never add up in the worker's 4 GB. A worker job that finds the
  lock taken logs `waiting for another heavy job to end` and waits at most 2 hours; then it
  gives up (logged as a failed job) and runs again at its next time, so a fit started by hand
  and left suspended cannot stop the nightly snapshots. The lock file is created readable by
  all and opened read-only, so it serves whichever user created it; a symbolic link in its
  place is refused. Downloads (GTFS-NL, the Rijden de Treinen months) run outside the lock,
  and the Rijden de Treinen downloads stop after 30 minutes in all. Polling is never held up.
- **Loading.** The API reads the model when it changes (checked every 30 s with the snapshot),
  as a reload of the engine. A missing or refused file, or one the engine cannot index, means
  no line model: the API logs the kind of failure, and those changes stay unknown; the
  timetable stays in service.
- **By hand.** In the worker container,
  `docker compose exec worker python -m sprinter_data.delays.line_fit --archive /data/archive/realtime --feed /data/raw/gtfs-nl/gtfs-nl.zip --out /data/models/line-delay-model.arrow`
  summarises the days without a current summary, fits, writes the file and prints the coverage
  per mode (lines, entries per level, arrivals at the line level, days read); with `--summary`
  and `--out` it prints the coverage of the file only. Its archive lies in the data directory
  (`<data>/archive/realtime`), so it takes the heavy-job lock of that directory: while the
  worker's nightly (from 04:30) or monthly job (the 5th, from 05:30) runs, it prints
  `waiting: another heavy job holds …` and starts when that job ends (`--lock FILE` names
  another lock file). In a checkout, `make line-delays ARCHIVE=dir FEED=gtfs-nl.zip [OUT=file]`
  does the same (without `OUT` it writes `data/models/line-delay-model.arrow`, which git
  ignores; an archive outside a data directory takes no lock).
- **Memory and time.** Measured on the development machine (macOS, Apple silicon, all cores;
  peak resident memory of the Python process, imports included) with a synthetic national day:
  167,000 trips, 2.5 million stops and 10.0 million archive events (one 95 MB compacted file),
  2,500 lines.
  - Summarising that day (in eight slices by trip): 1.6 s, at most 1,072 MiB. The compaction
    before it (`compact_day`) reads the whole day into memory: 1.8 s and at most 2,810 MiB for
    the same day in 200 parts.
  - Fitting 56 such day summaries (167,548 rows and 1.1 MB each): 0.6 s, at most 714 MiB;
    writing the model with its checks raises that to at most 1,144 MiB. The model holds 347,130
    entries (2,430 bus, 60 tram and 10 metro lines) in a 49 MB file.
  - Reading that model in the API: 0.1 s, at most about 150 MiB above what the process held
    before, of which the index keeps 47 MiB per engine in service (one more while a new engine
    loads next to it).

## The API's limits and its database

| What | Value | Where it is set |
|---|---|---|
| Request body | 64 KiB for `POST /api/search`, `POST /api/reestimate` and `POST /api/coach`; 16 KiB for `POST /api/outcomes`, `PATCH /api/outcomes/{id}` and the passkey `…/finish` routes; 8 KiB for `PUT /api/profiles`; 16 KiB for `PUT /api/favourites`; 26 MiB for `POST /api/outcomes/import`; 4096 bytes for any other request. 413 beyond, by declared `Content-Length` or by the bytes read | `sprinter_api/limits.py` |
| Rate limits | searches, re-estimates and coach advice: 30 per account and 60 per client address in any 60 s; `POST /api/live`: 12 per account per minute, and 60 calls to NS per minute for all accounts, at most 10 of them for one account (and only 3 once 45 are spent); `POST /api/coach`: 30 calls to NS Virtual Train per minute for all accounts, at most 12 of them for one account (and only 3 once 23 are spent); per account: 60 changes per minute, 120 reads per minute, 3 imports and 3 exports per hour; sign-up options: 10 per address per hour; sign-in options: 30 per address per minute (120 per IPv6 /48); recovery requests (codes and links): 10 per address per minute (40 per /48), whatever their result; registration and step-up options: 10 per account per minute (429 with `Retry-After`) | `SPRINTER_*` settings (section 1), `sprinter_api/limits.py` |
| One at a time | one outcome import and one export on the whole server (503 `busy`); one recovery attempt per client address; 2 scrypt hashes in the process | `sprinter_api/app.py`, `accounts/tokens.py` |
| Per account | at most 20 sessions (a new one ends the least recently used) and 10 passkeys | `sprinter_contracts/account.py` |
| Sign-up | 3 accounts per client address per hour, 20 per day overall, 200 accounts at most (429 `sign-up-limit`); the admin changes them in the app | `SPRINTER_SIGN_UP*`, `SPRINTER_MAX_ACCOUNTS`; then the database |
| Failed attempts | passkey sign-ins and step-ups, recovery codes and links (per address) and the device token: 5 failures within 10 minutes lock the key out for 15 minutes; recovery codes per username: 30 failures within 24 hours pause it for an hour (429; this count is not kept for new names once its table is full) | `FailureThrottle`, `sprinter_api/auth.py`, `limits.py` |
| Sessions | 30 days after the last use, 180 days at most; recovery sessions 15 minutes; a passkey check opens admin and sensitive account routes for 5 minutes | `sprinter_api/accounts/store.py` |
| Retention | accounts unused for 548 days are deleted (never the last enabled admin), audit entries after 365 days; checked at start and every 6 hours | `SPRINTER_INACTIVE_DAYS`, `SPRINTER_AUDIT_DAYS` |
| Concurrency | 2 searches, re-estimates or coach-advice computations at a time on the server, and one at a time per account: an account's next request waits for its previous one before it waits for a slot, so one account never holds both slots; a request that has neither its account's turn nor a slot after 5 s gets 503 (`busy`). Several accounts can still fill both slots, and with sign-up `open` one person can create several (3 per address per hour); the admin can set sign-up to `invite` or `closed` (decision D17) | `HostOptions`, `sprinter_api/engine_host.py` |
| Warm-up wait | before the first engine is in service, a search waits up to 20 s, then 503 (`warming-up`, `Retry-After: 5`) | `HostOptions` |
| Data check | snapshot pointer and both delay models compared every 30 s; the realtime overlay file every 5 s | `HostOptions` |
| Learning | fits run in one background worker, one at a time for the server: an account's log is fitted again 2 s after its latest change, and no sooner than 10 s after its previous fit. Every fit is stored with the account's calibration view, which is served from there. After a restart an account whose stored fit is current plans with it and is not fitted again; one that changed since, and every account after a new timetable, plans with its stored fit at once while it is fitted again. One request per account waits up to 2 s, on the event loop, for an account's first fit, which goes ahead of fits queued less than 30 s earlier. A failed fit, or one that cannot read the log, is tried again after 60 s, doubling up to 30 minutes. At most 4 calibrated engines (only searches keep them) and 64 calibration views are kept in memory | `HostOptions`, `SPRINTER_CALIBRATED_ENGINES` |
| Search size | departures searched at most 4 hours (leaving after: `earlierS` and `windowS` together), at most 5 transfers | `sprinter_contracts/search.py` |
| Profile values | pace on the flat 0.5–8 m/s; stairs up and down 0.1–2 vertical m/s; escalator speed on top of the belt 0–3 m/s; getting off and own reserve 0–120 s; confidence floor 0–1 or none (422 beyond) | `MobilityProfile`, `sprinter_contracts/search.py` |
| Outcome log | at most 20,000 records per account (409 `outcome-log-full` beyond), the most one export or import file holds. An export at the cap is at most 24.99 MiB (records of the largest allowed size, live context, inbound arrival and personal estimate included; about 11.79 MiB for typical ones), within the import limit | `MAX_RECORDS`, `sprinter_contracts/outcome.py` |
| Memory | `mem_limit: 3g` for the api container, `4g` for the worker | `compose.yaml` |

- **Engine.** The api container loads the current snapshot into memory and runs one warm-up
  search before it plans (numba compiles the search at that point). With buses nationwide, in
  the container on the development machine, the first snapshot loads in about 3 s and its
  warm-up takes about 7 s; a later snapshot in the same process loads in about 2 s and warms up
  in under 1 s. While a new snapshot loads, the previous engine keeps answering (without its
  realtime timetable: those searches use planned times), so for a few seconds after the nightly
  build the api holds two.
- **Memory.** Measured in the container: the image run as `compose.yaml` runs it (read-only
  root, `/tmp` on tmpfs, no capabilities, uid 10001, `mem_limit: 3g`, the data on a named
  volume; without an NS key, so without live mode and coach advice, and with the per-address
  search limit raised, as every request came from one address), with `docker stats` sampled
  every 0.5 s (it counts anonymous memory and active page cache) and the cgroup's `memory.peak`
  (all memory, page cache included, the highest since the container started) and
  `memory.events` read at the end of each step. The data: a 5-day
  snapshot with buses nationwide (Monday 11 to Friday 15 January 2027 of the 2026-12-11 feed:
  20,708 complexes, 587,591 trips, 11.14 million stop events), the delay model, 31 accounts (30
  holding 20,000 outcomes each, of transfers the engine plans on that snapshot, and one empty
  account for the import; a 489 MB `sprinter.db`), and a synthetic overlay of every trip running
  between 07:00 and 10:00 on the Monday (26,910 trips, 0.53 million stop updates, a 22 MB file;
  0.5 % of the trips cancelled, 0.3 % of the stops skipped, 2 % of the rail stops on another
  platform), written anew with the current time every 60 s. Peaks in `docker stats`:
  - 1,606 MiB with the engine warm and idle and the overlay's realtime timetable built;
  - 1,883 MiB while the 30 accounts opened the app and their 30 fits ran (one at a time, about
    10 s each);
  - 1,805 MiB with 30 searches sent at once, one per account (trains, buses, train to bus, tram
    and metro, arriving by, Earlier and Later pages, some with modes chosen);
  - 2,151 MiB with a new overlay every 20 s for 5 minutes while 4 clients searched without
    pause, each in turn as 7 or 8 of the 30 accounts (761 searches, all with live data and
    calibration). Between two overlays memory fell back to 1,690–1,820 MiB: only the newest
    realtime timetable is kept;
  - 2,074 MiB through a snapshot reload while 4 accounts searched as often as their limit
    allows (30 a minute each); the new engine was in service, with live data, 17 s after the
    snapshot pointer changed;
  - 1,878 MiB with a 20,000-record import, 7 export attempts (one ran, six got 503 `busy`) and
    6 searches at once.

  Over the whole run the cgroup's `memory.peak` reached 2,268 MiB; page cache held 314–332 MiB
  at the end of each step. `memory.events` counted no `max`, `oom` or `oom_kill` event, and no
  swap was used. Anonymous memory was 1,308 MiB idle and 1,460–1,558 MiB after the steps with
  searches. Asked one at a time, the 30 searches took 0.06–1.27 s (median 0.44 s); while four
  clients searched, a search took up to 7.4 s, the wait for one of the two slots included. Of
  30 searches sent at once, 11 were answered at the first attempt; the others got 503 `busy`
  after waiting 5 s, and retries a second later answered every one within 14.4 s of the start.

  The image sets `MALLOC_ARENA_MAX=2`: with glibc's default of one malloc arena per busy thread,
  a run like this one on a train and metro timetable left 752 MiB of anonymous memory instead of
  566 MiB. More service days (`SPRINTER_SNAPSHOT_DAYS`) make the engine larger; measure again
  before raising them. With trams enabled (decision D31; 1,231 complexes and 1.43 million stop
  events over 5 days, against 679 and 0.53 million without), one engine measured outside the
  container with the 1,061 station maps peaks about 100 MiB higher than without trams (609
  against 510 MiB, loaded, warmed up and after 30 searches six at a time; median search 533
  against 162 ms).
- **Memory with buses.** With buses nationwide (decision D32; a 5-day snapshot of 21,566
  complexes, 607,049 trips and 11.47 million stop events) the engine host was measured outside
  the container, through `EngineHost` as the API runs it, as macOS's physical footprint
  (anonymous and compressed memory; `MallocLargeCache=0`, so freed large blocks go back to the
  system as glibc returns them; the resident size adds about 250 MiB of shared libraries,
  numba's LLVM among them), with a synthetic overlay that updates every trip running between
  07:00 and 10:00 on a Monday (27,936 trips, 548,207 stop updates, a 23 MB file):
  - 796 MiB with the engine loaded and warmed up (7–10 s), 895 MiB at most while loading;
  - 1,045 MiB once the overlay's realtime timetable is built (read and built in the background
    in about 1 s);
  - 1,070 MiB once, on top of that, four calibrated engines (`SPRINTER_CALIBRATED_ENGINES`)
    have searched once each and the engine in service has searched with four more profiles;
  - 1,101 MiB after ten more overlays, each read, built and published in turn: only the
    published overlay's realtime timetable is kept, and at most 1,350 MiB is in use while the
    next one is built next to it;
  - at most 1,913 MiB during the nightly switch from that state, with two threads searching
    all the time: the new snapshot loads next to the engine in service (which keeps searching,
    without its realtime timetable and calibrated engines) until the new engine's realtime
    timetable is built. The switch took 3.3 s, and 15 searches ran meanwhile.
  - Of the warm engine, the snapshot's stop events take 339 MiB and its trips 44 MiB. The first
    search adds about 80 MiB for the compiled search. The path catalog holds the candidate
    paths of every platform pair within a complex (134,253 pairs, 140,997 candidates, 9,792
    escalators) as arrays of 7.5 MiB, and each profile searched with adds a movement table of
    1 MiB, up to the 32 profiles the caches keep. A realtime timetable adds about 250 MiB (its
    own times, 184 MiB, the search's pattern index and the realtime flags), 57 MiB more when a
    stop changes platform and 23 MiB more when a trip is cancelled or a stop skipped.
  - A calibrated engine shares the timetables, the trip index and the path catalog (with its
    movement tables) of the engine in service, and holds 4–6 MiB after its first search.
  - Two searches at the same time take about as long as one (the compiled search releases the
    GIL): four long rail queries took 0.42–0.88 s each alone and 1.03–1.11 times as long two at
    a time.
- **Calibrated engines.** An account whose outcomes give a calibration plans with an engine of
  its own on the same timetable, which searches the timetables of the engine in service
  (shared, built once) and shares its path catalog, so it holds only its calibrated transfer
  and risk models and their tables (4–6 MiB on the nationwide snapshot, above); its first search
  builds no timetable. The API keeps
  `SPRINTER_CALIBRATED_ENGINES` (4) of them, for the accounts that searched most recently. When
  a new timetable starts loading they are dropped first, so they are not held next to the new
  engine.
- **Database.** `/data/sprinter.db` is a SQLite file, created with mode 0600 and owned by the
  container user (uid 10001). It holds the accounts (passkeys, sessions, recovery codes, links,
  the audit log, profiles, favourites, app settings), each account's outcome log and learning
  setting, and the sign-up settings. Its schema version is in `PRAGMA user_version` (4). An
  older file is migrated on first use: schema 1 and 2 files gain the account tables, and their
  outcomes and learning setting wait, unclaimed, for the first admin account; schema 3 files
  gain the favourites table and the accounts' `onboarded` setting (their copy is
  `sprinter.schema3.db`). An API that finds a newer version than it
  knows answers 503 instead of changing the file. A migration first writes a checked copy,
  `sprinter.schema<old version>.db` (see "Roll back" above), which keeps outcomes and accounts
  deleted later until it is deleted. The file is backed up with the volume; each account exports
  its own data from the app (`GET /api/account/export`, `GET /api/outcomes/export`).

## Notes

- Neither container publishes a host port; only NPM reaches the API over the proxy network.
- The root filesystem is read-only; everything the services write goes to `/data` or `/tmp`.
  numba keeps its compiled code in memory only, so the API needs no writable cache directory.
- The nightly timetable covers `SPRINTER_SNAPSHOT_DAYS` service days from today (default 5,
  1–14). More days let you plan further ahead, and make each snapshot (and the api container's
  engine) larger. The day count is part of the snapshot id, so a changed setting takes
  effect at the next nightly run. A restart builds a snapshot only when there is no current one,
  or when the current one was built by another version of the snapshot builder, or with another
  mode configuration or NS change-times file than the image holds (next items). The id ends with
  all three: `-b` and the builder's version, `-m` and the first 8 hex digits of the sha256 of
  `config/modes.yaml`, then `-ct` and the change-times file's first 8 hex digits
  (`…-b7-m1a2b3c4d-ct1a2b3c4d`).
- `config/modes.yaml` (part of the image at `/app/config`) says which modes the timetable holds
  (train, metro, tram and bus are enabled). The snapshot builder keeps only the routes of enabled
  modes. Its sha256 is part of the snapshot id, so a new image with another mode configuration
  builds today's snapshot again when the worker starts. When the file cannot be read, the worker
  tries to build, and the build fails with the reason in the worker's log.
- NS's standard change time per station (`data/official/ns-change-times.csv`, CC0 1.0, decision
  D28) is copied into the image at `/app/data/official/`, and the worker's snapshot build reads
  it from there. Self-hosting needs no NDOV account or agreement: neither container contacts
  NDOV. The file's sha256 ends the snapshot id (`-ct` and its first 8 hex digits), so a new
  image with a refreshed file builds a new snapshot when the worker starts. When the file is
  missing or invalid, the worker logs a warning and builds the timetable with every station's
  change time unknown (`-ctnone`): the official options then use the defaults in
  `config/modes.yaml`. Refreshing the file is a maintainer task (`make ns-change-times`, see
  `data/official/README.md`).
- `compose.yaml` limits the worker to 4 GB of memory (`mem_limit: 4g`), for the nightly
  snapshot build and the monthly refit. The snapshot build of five service days of the whole
  feed with buses (2026-12-11 feed, Monday 14 to Friday 18 December 2026: 11.5 million stop
  events, 607,000 trips, 21,557 complexes) peaked at 2.5–2.8 GiB resident memory and took
  3.4–3.9 s, measured three times on the development machine with `/usr/bin/time -l`
  (`python -m sprinter_data.snapshot.build`). The builder reads only the stop-time columns it
  uses, parses each GTFS stop time once, repeats only compact numeric columns per service date,
  and writes the Arrow files from those columns.
- The worker keeps the current snapshot and the most recent previous one; older snapshots are
  deleted after each nightly build.
- Station maps (`data/stations/stoparea_*.json`, built from OSM with `make stations` and reviewed
  in git) are copied into the image at `/app/stations`, and `SPRINTER_STATIONS_DIR` points
  there. After changing them, rebuild the image. To serve station maps from the volume, set
  `SPRINTER_STATIONS_DIR` to a directory under `/data`.
- The stations' other names for the station picker (`config/station-aliases.yaml`: nicknames,
  short forms, former names by NS station code) are part of the image at `/app/config`. The API
  reads the file whenever it loads a timetable; after changing it, rebuild the image. A file
  that cannot be read gives no other names and a warning in the API's log.
