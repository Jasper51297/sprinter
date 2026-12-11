# Security (threat model, short)

Sprinter's server is a single-user, self-hosted service that is **reachable from the
internet** through Nginx Proxy Manager (NPM). It holds one valuable secret (the NS API key) and
no personal data. Decisions D3/D4 and CLAUDE.md rules 4, 9 and 10 set the frame.

## Assets

| Asset | Where | Why it matters |
|---|---|---|
| NS API key | server `.env` only | Abuse burns the quota or gets the key revoked (NS terms). |
| Device-token hash | server `.env` | Gate to every `/api` route. Only the SHA-256 is stored. |
| OVapi contact string | server `.env` | Identifies us to OVapi; not secret, but personal. |
| Timetable, overlay, delay model | `/data` volume | Public data; integrity matters (wrong data = wrong bets). |
| Journey history, outcomes | the phone only (IndexedDB) | Personal; never sent to the server. |

## Threats and mitigations

- **Unauthenticated use of the API / NS quota.** Every `/api` route requires
  `Authorization: Bearer <device token>`; the server hashes it and compares digests with
  `hmac.compare_digest`. Five failures from one client within 10 minutes lock that client out
  for 15 minutes (429). Without a configured hash the API refuses everything (fail closed).
  `/api/live` is cached for 15 s per train, so even a valid client cannot hammer NS.
- **Token brute force.** Tokens are 256-bit random (`secrets.token_urlsafe(32)`), so guessing is
  infeasible; throttling keeps noise and CPU down. The per-client key is the address uvicorn
  derives from `X-Forwarded-For`, trusted **only** from `FORWARDED_ALLOW_IPS` (NPM). If that is
  misconfigured, all clients share NPM's address and a lockout hits everyone: safe, but annoying.
- **Cross-site use from a browser.** No CORS headers at all; requests whose `Origin` is not
  `SPRINTER_PUBLIC_ORIGIN` (or that the browser marks `Sec-Fetch-Site: cross-site`) get 403.
  The token is a bearer header, not a cookie, so CSRF does not apply.
- **XSS / injection in the PWA.** Strict CSP (`default-src 'self'`, no inline script or style,
  `object-src 'none'`, `frame-ancestors 'none'`), `nosniff`, `Referrer-Policy: no-referrer`,
  COOP/CORP same-origin, HSTS. The API returns JSON or files only; inputs are validated by the
  pydantic contracts (unknown fields rejected), and validation errors never echo input.
- **Path traversal.** Snapshot files are served only if listed in the snapshot's manifest;
  station ids must match a strict pattern and resolve inside the stations directory.
- **Oversized requests.** POST bodies must declare a length of at most 4 KB.
- **Secret leakage.** Secrets live only in `.env` (gitignored, `.dockerignore`d, never in the
  image), are `SecretStr` in code, and are never logged or sent to the client. Nothing reaches
  a `VITE_*` variable. `make ns-check` prints statuses and field names only.
- **Container escape / tampering.** Non-root user (uid 10001), read-only root filesystem,
  all capabilities dropped, `no-new-privileges`, base images pinned by digest, dependencies
  locked (`uv.lock`, `package-lock.json`), npm install scripts disabled in the image build.
  Only the API joins NPM's network; nothing publishes a host port.
- **Upstream etiquette as a security property.** OVapi: <= 1 request per feed per minute,
  conditional GET, User-Agent with contact, backoff on 429. NS: server-side only, paced,
  `Retry-After` honoured. Being cut off by an upstream is a denial of service on ourselves.

## Logging and privacy

- Logs are technical only: method, **route template** (`/api/stations/{complex_id}`), status,
  duration; upstream path and status. Never request bodies, query strings, tokens or keys.
- uvicorn's access log is off (it would log query strings), and httpx's request logging is
  capped at WARNING because it logs full upstream URLs (NS query strings name trains and dates).
- Anything that identifies a journey travels in a POST body (`/api/live`), never in a URL, so
  it does not show up in NPM's access log either.
- The realtime overlay is fetched whole before searches (`GET /api/overlay`, no parameters), so
  that request says nothing about the journey. It is sent with `Cache-Control: no-store` and the
  app keeps it in memory only. After a 401 the app stops asking for it until it restarts, so a
  wrong token does not keep adding failed attempts towards the lockout.
- Container logs rotate (10 MB x 3). The realtime archive holds public transit data only.

## Residual risks

- A stolen phone (or token) grants API access until the hash in `.env` is replaced. Rotate by
  generating a new token, updating the hash and restarting the API.
- NPM terminates TLS; traffic between NPM and the API on the Docker network is plain HTTP.
- The NS quota is not published; a bug that loops on `/api/live` is bounded by the 15 s cache
  per train but not by a global budget yet.
- Dependency and image updates rely on Dependabot and the CI audit; the image itself is not
  scanned yet (Trivy in CI would close that gap).
