# Deploying behind Nginx Proxy Manager

Sprinter runs as two containers from one image (`compose.yaml`): **api** (FastAPI + the built
PWA) and **worker** (realtime poller, nightly snapshot, monthly delay model). Both share the
`sprinter-data` volume. Threat model: `docs/security.md`.

## 1. Prepare `.env`

Copy `.env.example` to `.env` next to `compose.yaml` and fill in:

- `NS_API_KEY`: from <https://apiportal.ns.nl>.
- `SPRINTER_DEVICE_TOKEN_SHA256`: generate a token on a trusted machine and store only its hash:
  ```sh
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # enter this in the app once
  printf '%s' "<token>" | shasum -a 256                            # put this hex in .env
  ```
- `OVAPI_USER_AGENT_CONTACT`: how OVapi can reach you (an e-mail address or URL).
- `SPRINTER_PUBLIC_ORIGIN`: e.g. `https://sprinter.example.org` (exactly what the browser shows).
- `SPRINTER_PROXY_NETWORK`: the Docker network NPM is attached to (`docker network ls`; often
  `npm_default`).
- `SPRINTER_PROXY_IPS`: NPM's address or subnet on that network
  (`docker network inspect <network>`), e.g. `172.18.0.0/16`. Only this source may set
  `X-Forwarded-For`; the API throttles failed logins per real client address.

`chmod 600 .env`. It is never copied into the image.

## 2. Build and start

```sh
docker compose build
docker compose up -d
docker compose logs -f worker   # first start downloads GTFS-NL (~280 MB) and the delay archive
```

On first start the worker builds today's snapshot and fits the delay model; until then the API
answers 503 on `/api/snapshot/manifest` and `/api/delay-model`. Health: `docker compose ps`
(the api container has a healthcheck on `/healthz`).

## Testing locally (before or next to the real deployment)

`compose.local.yaml` layers on `compose.yaml` for a test run on your own machine. It uses the
same image, `.env` and hardening, but:

- **publishes the API on `127.0.0.1:8000` only**, so other machines can't reach it (another
  port: `SPRINTER_LOCAL_PORT` in `.env`);
- **needs no Nginx Proxy Manager network**;
- **checks the browser's origin against the address you opened** (`localhost` or `127.0.0.1`)
  instead of `SPRINTER_PUBLIC_ORIGIN`;
- **runs as project `sprinter-local`**, with its own image tag (`sprinter:local-test`) and data
  volume. A production stack on the same machine is not touched.

```sh
make local-up      # build + start api and worker; open http://localhost:8000
make local-logs    # follow both logs (first start: timetable download + build, about 1 minute)
make local-down    # stop; data is kept (make local-down V=1 deletes the local data volume)
```

Enter your device token under **Settings**, then reload the page once. The worker downloads the
national timetable and the delay archive on first start; until then the app shows demo data.

**Phones:** the local port is not reachable from a phone. Even on a LAN address, a browser only
allows the app's offline storage over HTTPS (or on `localhost`), so test on a phone through the
real NPM deployment.

## 3. NPM proxy host

In NPM, *Hosts -> Proxy Hosts -> Add Proxy Host*:

- **Domain names:** `sprinter.example.org`
- **Scheme / Forward hostname / port:** `http` / `sprinter-api-1` (the api container's name on
  the shared network) / `8000`
- **Block common exploits:** on. **Websockets support:** off (not used).
- **SSL tab:** request a Let's Encrypt certificate; enable **Force SSL**, **HTTP/2** and
  **HSTS** (the app also sends HSTS).
- **Advanced tab** (optional): `client_max_body_size 16k;` and `proxy_hide_header X-Powered-By;`.
  Keep NPM's access log in mind: journeys never appear in URLs, but it records client IPs.

NPM must forward `X-Forwarded-For` (it does by default).

## 4. Updating

```sh
git pull
docker compose build --pull
docker compose up -d
```

Data in the `sprinter-data` volume (snapshots, overlay, archive, delay model) survives updates.
To rotate the device token: new token, new hash in `.env`, `docker compose up -d api`.

## Notes

- Neither container publishes a host port; only NPM reaches the API over the proxy network.
- The root filesystem is read-only; everything the services write goes to `/data` or `/tmp`.
- The nightly timetable covers `SPRINTER_SNAPSHOT_DAYS` service days from today (default 5,
  1–14). Each day adds about 0.7 MB to the phone's daily download (gzipped; 5 days ≈ 3.3 MB) and
  about 3.5 MB once unpacked on the phone. The day count is part of the timetable's id, so a
  changed setting is built at the worker's next start or nightly run.
- The worker needs ~1.5 GB of memory during the nightly snapshot build and the monthly refit
  (`mem_limit: 3g`).
- Station maps (`data/stations/stoparea_*.json`, built from OSM with `make stations` and reviewed in
  git) are copied into the image at `/app/stations`. After changing them, rebuild the image.
  `SPRINTER_STATIONS_DIR` points elsewhere if you want to serve them from the volume instead.
