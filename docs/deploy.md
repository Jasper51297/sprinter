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
- The worker needs ~1.5 GB of memory during the nightly snapshot build and the monthly refit
  (`mem_limit: 3g`).
- Station maps (`data/stations/stoparea_*.json`, built from OSM with `make stations` and reviewed in
  git) are copied into the image at `/app/stations`. After changing them, rebuild the image.
  `SPRINTER_STATIONS_DIR` points elsewhere if you want to serve them from the volume instead.
