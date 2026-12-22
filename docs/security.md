# Security (threat model)

Sprinter's server is a self-hosted service **reachable from the internet** through Nginx Proxy
Manager (NPM). Anyone with its URL can create an account (decision D17). It holds one valuable
secret (the NS API key), plans the journeys it is asked for, and stores personal data per
account: the outcome log (which trains someone took, where and when), mobility profiles and the
learning setting. Decisions D3, D16–D20 and CLAUDE.md rules 4, 9 and 10 set the frame.

## Assets

| Asset | Where | Why it matters |
|---|---|---|
| NS API key | server `.env` only | Abuse burns the quota or gets the key revoked (NS terms). |
| Device-token hash | server `.env` | Opens only the claim of the first admin account, while no admin exists (SHA-256 only). |
| OVapi contact string | server `.env` | Identifies the operator to OVapi; not secret, but personal. |
| Session tokens | the browser's `__Host-sprinter` cookie (HttpOnly); the SHA-256 in `sessions` | A token is the account until the session ends. |
| Passkeys | the user's authenticator holds the private key; `passkeys` holds the credential id, public key, signature counter, label and backup flag | The public key alone grants nothing. |
| Recovery codes | shown once; scrypt hashes in `recovery_codes` | A code and the username give a recovery session. |
| Invite and recovery links | shown once to the admin; SHA-256 in `links` | A recovery link gives a recovery session for its account. |
| Accounts | `accounts`: random id, username, WebAuthn user handle, role, created, last day of use, disabled, when the privacy notice was accepted, active profile | Usernames are chosen by people and may identify them. |
| Outcome logs | `outcomes`, per account; in `/data/sprinter.db` (SQLite, mode 0600) | Personal: which trains someone took, where and when. |
| Learning settings, profiles | `settings` and `profiles`, per account | Little by themselves; they travel with the account. |
| Favourites, app settings | `favourites` (the ordered list of from–to station pairs with the account's own labels, decision D25), `accounts.onboarded` and the modes left out of searches (`settings`, key `excluded-modes`, decision D34), per account | Favourites show which journeys someone makes often; their labels are free text. |
| What was learned | the API process's memory only, per account: speed factors, corrections per platform pair and time bucket, the history per station and pair, and up to 4 engines built with them | Derived from an outcome log: it shows which stations someone uses. |
| Audit log | `audit`: time, actor id, action, target id | Who did what to which account; no journeys, usernames or addresses. |
| Pre-migration copies | `/data/sprinter.schema<version>.db` (mode 0600) | The database as it was before a schema migration, deleted rows included. |
| Journeys asked for | request bodies of `/api/search` and `/api/reestimate`, in memory while planning | Personal; not stored and not logged. |
| The phone | the session cookie, and the latest search's answers (with the pages "Earlier" and "Later" added, at most six) in IndexedDB; on a phone the single-user app was used on, its device token, until the claim or until the app sees that an admin exists | The cookie is the account's credential in that browser. |

## Accounts

**Sign-up** (`/api/auth/signup/…`). A username is 3–24 characters `a–z 0–9 _ -`; capitals are
accepted and stored in lower case, so names that differ only in case are one name. A reserved
list (`admin`, `root`, `support`, `sprinter`, `security` and others, and names starting with
`admin`, `sprinter`, `support` or `official`) is refused. No e-mail address or real name is
asked. The privacy notice must be accepted; the time is stored. The new account gets one passkey
and 8 recovery codes, shown once. The sign-up mode (`open`, `invite`, `closed`) and the caps are
checked when the options are asked for and again when the account is created; in the `invite`
mode a single-use invite link is spent in the same transaction that creates the account. No
sign-up is possible while no admin account exists.

**Passkeys** (`sprinter_api/accounts/passkeys.py`, the `webauthn` package by Duo Labs). The RP ID
is the host name of `SPRINTER_PUBLIC_ORIGIN` and the expected origin is that origin exactly;
without the setting only `localhost` gets a relying party (for local testing) and the passkey
routes answer 503 elsewhere. Registration requires a discoverable credential and user
verification, with attestation `none`; authentication requires user verification and a
signature counter that grows (or stays 0, as synced passkeys report); the stored counter only
moves forward. Ceremonies without a session (sign-up, sign-in, the claim) keep nothing on the
server while pending: the challenge is a token signed with HMAC-SHA256 under a key made at
process start and held in memory only (never in `.env` or the database). It names the ceremony,
its expiry (5 minutes) and, for sign-up and the claim, the username, user handle and invite; a
finish request is checked against the MAC (constant-time), the ceremony and the expiry before
the WebAuthn response, and the challenge is recorded as spent only after that response
verified, so it works once (at most 100,000 live spent challenges are held; beyond, a finish
answers 503 `busy`). A restart ends pending ones. Signed-in ceremonies (a new passkey, step-up)
keep 32 random bytes in memory with the account and session, removed when a finish request names
them and expired after 5 minutes; one account holds at most 4 pending (a new one drops its
oldest), and a full store (10,000 live challenges) refuses new ones (503 `busy`).
Registration and step-up options are limited to 10 per account per minute. A finish request
whose challenge is unknown, forged, expired or spent answers 400 `challenge-expired` and is not
counted as a failed credential. Sign-in sends no credential list: the browser offers the passkeys it holds for
the site, so sign-in needs no username; the assertion must carry the account's user handle. An
account may have up to 10 passkeys (409 `passkey-limit`); the last one cannot be removed.

**Sessions.** A session token is 32 random bytes (256 bits) in the cookie `__Host-sprinter`:
`Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, no `Domain`. The server stores only its
SHA-256. A session ends 30 days after its last use, 180 days after it began, at sign-out, when
it is revoked from the account's session list ("sign out the others" or one by one), when the
passkey it was opened with is removed, and when the account is disabled or deleted. An account
holds at most 20 sessions; a new one ends the least recently used. Each sign-in, sign-up,
recovery and claim issues a new token and ends the browser's previous session. A request that
names an account in `X-Sprinter-Account` other than its session's is refused (409
`account-changed`) before anything runs, so a tab that missed a sign-in as someone else files
nothing under the wrong account.

**Step-up.** A passkey check in the session (`/api/auth/step-up/…`, or the sign-in, sign-up or
claim that began it) opens, for 5 minutes, the admin routes and the sensitive account routes:
adding a passkey, removing one, new recovery codes and deleting the account. The step-up
accepts only the session's own account's passkeys.

**Recovery.** A recovery code with its username (`/api/auth/recover`) or a recovery link an
admin issued (`/api/auth/recover/link`, single use, 24 hours) gives a *recovery-only* session of
15 minutes. The guard lets it reach the auth state, sign-out and the two routes that register a
passkey, nothing else (403 `recovery-only`). Registering a passkey there ends every session of
the account and starts a new full session. A code is spent by the request that uses it; the
other codes stay valid until "new recovery codes" replaces the whole set. A disabled account
cannot recover (403); neither its code nor its link is spent.

**The claim.** While no admin account exists (enabled or disabled), `POST
/api/auth/claim/options` and `…/finish` accept the device token (`Authorization: Bearer`,
compared as SHA-256 with `hmac.compare_digest`, throttled per address; 503 when no valid hash is
configured). The claim creates the admin account with a passkey, gives it the outcome log and
learning setting from before accounts (rows whose `account_id` is empty) and the profiles the
phone sends, in one transaction. Once an admin exists, both routes answer 409 without looking at
the token, and no other route ever accepts it.

**Admin** (`/api/admin/…`). Every route needs the admin role and a step-up within 5 minutes and
writes an audit entry, views included. Admins list accounts (username, created, last day of use,
role, disabled, and the number of outcomes, passkeys and sessions), disable and enable them
(disabling ends their sessions and refuses their sign-in and recovery), delete them, grant and
revoke the role, issue recovery and invite links (shown once), set the sign-up mode and caps,
and read the audit log. No admin route returns outcomes, profiles, settings or anything learned.
An admin cannot disable or delete their own account there, and no change (by an admin, the
account itself or the inactive cleanup) may leave the server without an enabled admin (409
`last-admin`).

**Self-service** (`/api/account/…`). Passkeys (add, rename, remove), sessions (list, end one,
end the others), new recovery codes, export of everything the server holds about the account
(`AccountExport`: account, passkey metadata without keys, sessions, the number of unused
recovery codes, profiles, learning setting, outcomes and the audit entries about it, in which
other accounts, an admin who acted on it included, appear by random id only), the account's own
security events (`GET /api/account/events`: passkeys added, renamed and removed, recovery codes
and links used, sessions ended, new recovery codes, and what admins did to it; the actor is
"you", "admin" or "system", never another account), and
deletion (step-up, and the username typed again).

## What is stored, and for how long

| Data | Kept until |
|---|---|
| An account and all its rows (passkeys, sessions, recovery codes, links for it, profiles, favourites, settings, outcomes) | the account deletes itself, an admin deletes it, or it has not been used for `SPRINTER_INACTIVE_DAYS` (548 days by default, about 18 months), checked at start and every 6 hours; the last enabled admin is never deleted this way |
| The day an account was last used | replaced at its first use on a later day (the day only, never the time) |
| A session | 30 days after its last use, 180 days after it began (15 minutes for a recovery session), or its end above; ended sessions are deleted when found and by the cleanup |
| Invite and recovery links | their expiry (deleted by the cleanup), or the deletion of the account a recovery link is for |
| Audit entries | `SPRINTER_AUDIT_DAYS` (365 by default); an entry about a deleted account keeps its random id, which nothing else names |
| Passkey challenges | 5 minutes: signed-in ones in memory; others in the challenge itself, only spent ones in memory |
| Failure counts and rate-limit windows | in memory, at most 15 minutes for lockouts and one hour for windows; at most 10,000 keys each |
| What was learned | in memory, recomputed from the outcome log; dropped for a deleted account |
| Pre-migration copies | until deleted by hand (`docs/deploy.md`) |

Deleting removes the rows; `secure_delete` overwrites the freed pages of `sprinter.db`. Copies
outside that file keep what they held: the pre-migration copy, backups of the `sprinter-data`
volume, and an export someone downloaded.

## Threats and mitigations

- **Unauthenticated use of the API / NS quota.** Every `/api` route outside the short public
  list (auth state, sign-up, sign-in, the two recovery routes) and the claim needs a session.
  The guard (`sprinter_api/guard.py`, the outermost middleware) resolves the cookie before
  routing and before a single body byte is read, so a request without a session costs neither
  parsing nor memory (401 `signed-out`; an ended session's cookie is cleared in that answer).
  `/api/live` is limited per account and by a server-wide budget of NS calls per minute, of
  which one account may use 10 (of 60 by default), and only 3 once three quarters of the
  minute's calls are spent, so a few busy accounts cannot spend it for everyone; on top come its
  15 s cache per train (NS's refusals included) and one NS call per train at a time.
  `/api/coach` (decision D30) counts against the routing limits (30 per account and 60 per
  address per minute) and has its own budget of NS Virtual Train calls: 30 per minute for the
  server, 12 per account, with the same fair share (`SPRINTER_COACH_NS_CALLS_PER_MINUTE`,
  `SPRINTER_COACH_NS_CALLS_PER_ACCOUNT_MINUTE`); a spent budget answers 429 `rate-limited` with
  `Retry-After`. Compositions are cached in memory, 120 s for an answer and 60 s for NS's
  refusal or an answer the parser refuses, at most 2,000 entries, with one NS call per train and
  station at a time; all calls of one request together wait at most 8 s (5 s each), on their own
  HTTP client so they never hold up live data. Every call's outcome is collected, an answer that
  cannot be read is kept as a refusal and only the exception's type is logged. Without the NS
  key the route answers 503 `not-configured`.
- **What one account can learn of another's coach advice.** The cache is shared, so an account
  sees a cached composition only for a train and station it asked for itself within the 120 s
  (at most 20,000 such pairs remembered): a re-estimate with train numbers reads only those, and
  an account's first use of an entry another account fetched costs it one call from its budget,
  as a call to NS would (a 429 when its budget is spent). Neither the answers nor the budget tell
  whether another account asked for a train. An answer from the cache is quicker than one from
  NS.
- **Untrusted input in coach advice.** The request carries an itinerary as the search returned
  it, within the routing body limit (64 KiB). The route (`app.py`, `strict_body`) first reads
  the JSON with every float required finite (no `NaN`, `Infinity` or overflowing `1e400`) and
  every integer within ±2⁵³, then the `CoachRequest` contract in strict mode (no numbers as
  text, no 0/1 as booleans), any refusal a 422 naming the fields. The contract requires rides and
  changes to alternate (at most 11 legs), the saving and every fallback's costs within 7 days
  either way, and epochs within 0–2³²−1. The server then finds each ride in the timetable in
  service by its trip, planned platforms and times, where passengers may board and alight, and
  checks each change against its rides (422 otherwise); it computes every estimate, risk and bet
  again, taking from the request only the rides, each change's fallback and the bet's reference,
  which affect only the answer to that account.
- **NS's answers** are read defensively. The client streams a Virtual Train answer and refuses
  it beyond 256 KiB, and refuses an answer that is not JSON or nests too deeply
  (`invalid-json`). The parser (`sprinter_data/ns/virtual_train.py`) keeps at most 20 units, 30
  coaches and 100 platform items and a length of 10–500 m; it reads only JSON numbers that fit a
  float (never text, booleans or huge integers), item types that are text, unit numbers and
  tracks of plain ASCII letters, digits and hyphens, and drawn widths of at least 1 px; a
  derived length that is not finite and positive refuses the answer. No image field is read. A
  train number and a station code must fully match `[0-9]{1,6}` and `[A-Za-z0-9]{1,8}` (ASCII
  only, no trailing newline) before they go into NS's URL.
- **Sign-up abuse and resource exhaustion.** Sign-ups are capped at 3 per client address per
  hour, 20 per day overall and 200 accounts (the admin can change all three, and close sign-up
  or make it invite-only). The day's count and the number of accounts come from the database,
  so a restart does not reset them; the admin screen shows when each cap last refused a
  sign-up, and a bulk action disables or deletes the user accounts created in a time range that
  have no outcomes and no favourites and never finished the first-run walkthrough. Sign-up options are limited to 10 per address per hour. Each account's outcome log holds at most 20,000 records, and the whole database at most
  `SPRINTER_MAX_DATABASE_MB` (outcome writes beyond answer 507 `storage-full`); deleting an
  account gives its pages back to the file system (incremental vacuum). Per account: 60 changes
  to outcomes, the learning setting and profiles per minute, 120 reads (outcome pages, status,
  the calibration view, events) per minute, 3 imports and 3 exports per hour. One import and
  one export run at a time on the whole server (503 `busy`); an import is read only once it has
  that slot and is parsed record by record, an export is streamed page by page, and the
  outcome list answers pages of at most 500, so neither holds a whole log as objects. The store's
  lock is held for each page or chunk only. Searches and re-estimates are limited to 30 per
  account and 60 per address per minute, and at most two run at a time, one per account (503
  `busy` after 5 s).
  A search considers at most 4 hours of departures (leaving after: the earlier departures
  `earlierS` adds and the window `windowS` together) and at most 5 transfers (422 otherwise).
  Fits of the learning loop run in one background worker, one at a time and once per account;
  status and the calibration view never fit or build an engine. At most 4 calibrated engines are
  kept (each 4–6 MiB on the nationwide 5-day snapshot with buses, measured outside a container
  on macOS: they share the timetables of the engine in service), and only searches keep them.
- **Search cost and fair turns.** With buses nationwide a search takes up to about 1.8 s
  (decision D32; measured on the development machine under macOS, outside a container). The
  engine host (`sprinter_api/engine_host.py`, `EngineHost.run`) runs at most two searches,
  re-estimates and coach-advice computations at a time for the server and one at a time per
  account: an account's request first waits for the account's previous one, then for a slot, so
  one account never holds both slots and its waiting requests hold none. Waiting for both
  together lasts at most 5 s, then 503 `busy`. Within its 30 requests a minute one account can
  keep one slot busy most of the time; it takes two accounts to keep both busy (residual risk,
  below).
- **Account takeover through recovery codes and links.** A code has about 59 bits. Each attempt
  is counted as a failure before its code is hashed, and one client address has one attempt in
  flight at a time, so concurrent requests cannot all pass the check. Only a verified code clears
  the failures; an attempt that was never checked (its username paused, or the server busy)
  gives back just its own count. Per client address, five failures within 10 minutes lock it out
  for 15 minutes; per username, 30 failures within 24 hours pause code recovery for an hour
  (soft enough that a stranger's few tries do not lock the owner out; an admin's recovery link
  still works). The per-username count fails open: when its table is full of other names, a new
  name is not counted, so made-up names cannot close recovery for everyone, and the per-address
  limit still bounds the attempts. At most 2 scrypt hashes (16 MiB each) run at a time in the
  process; a code check finding both slots taken answers 503 `busy` at once. Whatever their
  result, recovery requests (codes and links) are limited to 10 per address a minute and 40 per
  IPv6 /48, so busy answers cannot be repeated without bound. An unknown username costs the
  same scrypt hash and answers exactly as a wrong code. Codes are stored as scrypt hashes, links as SHA-256 of
  256-bit tokens, and both are single use (an update that must change exactly one row). A
  recovery session can only register a passkey, lasts 15 minutes and is never a step-up; the
  registration ends every other session of the account. Recovery links are issued only by an
  admin after a step-up, expire after 24 hours, and the admin can revoke them; the app keeps
  link tokens in the URL fragment, which browsers never send to a server.
- **Session theft and CSRF.** The cookie is `HttpOnly` (no script reads it), `Secure`, host-only
  (`__Host-`) and `SameSite=Strict`, so the browser does not send it with requests started by
  another site. On top of that every `/api` request is refused (403 `cross-origin`) when the
  browser marks it `Sec-Fetch-Site: cross-site` or its `Origin` is not `SPRINTER_PUBLIC_ORIGIN`,
  and every `POST`, `PUT`, `PATCH` and `DELETE` must declare `Content-Type: application/json`
  (415 otherwise), which an HTML form cannot send. There are no CORS headers. A stolen cookie
  still works until the session ends: the account's session list shows every session and ends
  them, a disable by an admin ends them all, and adding a passkey, removing one, new recovery
  codes and deletion need a fresh passkey check, so a cookie alone cannot lock the owner out.
- **Admin compromise.** Admin routes need the role and a passkey check within 5 minutes; a
  stolen admin cookie opens nothing admin once 5 minutes have passed since the last passkey
  check in its session. Every admin action is audited. The
  admin routes show account metadata and counts only, never outcomes or journeys. The last
  enabled admin cannot be demoted, disabled or deleted. Admins are made only by another admin
  (or the claim, once).
- **Username enumeration.** Sign-in needs no username, so it reveals none. Recovery answers the
  same for unknown names and wrong codes, at the same cost. Sign-up must say when a name is
  taken; that answer is limited to 10 sign-up attempts per address per hour (a residual risk,
  below).
- **Data isolation.** Every query of outcomes and settings names the account; their keys are
  (account, id), so two accounts may use the same record id without touching each other, and
  another account's id answers 404. Profiles, passkeys, sessions and recovery codes are read by
  account. What was learned is kept per account id, and an account without calibration plans
  with the uncalibrated engine; one account's outcomes never change another's plans. The tests
  check each of these (`server/tests/test_api_accounts.py`, `test_api_calibration.py`).
- **Log flooding.** Lockouts and full limiter tables are logged as WARNINGs at most once a
  minute per limiter, with the number of events since the line before, so a spread of addresses
  cannot write a line per address.
- **Brute force of tokens.** Session and link tokens are 256-bit random; the device token is
  generated the same way (`secrets.token_urlsafe(32)`, docs/deploy.md). Failed passkey
  sign-ins, step-ups, recovery attempts and claims are throttled per address. The per-address
  key is the address uvicorn derives from `X-Forwarded-For`, trusted **only** from
  `FORWARDED_ALLOW_IPS` (NPM); an IPv6 client counts by its /64 network. A key whose window
  still holds requests is never dropped to make room for others. When their table (25,000 keys)
  is full of open windows, the limits of sign-up and of recovery by address refuse new keys;
  they, the sign-in options and the recovery request limits also count each /64 under its /48,
  which may use four times the limit, so one subscriber's /64s cannot fill them. Other limits
  (10,000 keys) let new keys through uncounted when full. If `FORWARDED_ALLOW_IPS` does not
  name NPM, all clients share NPM's address and every per-address limit becomes global; the API logs a warning once when `X-Forwarded-For`
  arrives from a peer uvicorn does not trust.
- **XSS / injection in the PWA.** Every response carries a strict CSP (`default-src 'self'`, no
  inline script or style, `object-src 'none'`, `base-uri 'none'`, `frame-ancestors 'none'`),
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  a `Permissions-Policy` that allows geolocation for the app's own origin only
  (`geolocation=(self)`, decision D26) and turns off camera, microphone, payment and USB,
  COOP/CORP same-origin, and HSTS. The API answers JSON only; inputs are validated by the
  pydantic contracts (unknown fields rejected; JSON numbers only, within ranges: a profile's
  speeds and times have physically sensible bounds, so extreme values never reach the engine).
  A 422 names the failing fields by their schema names; the path is cut at the first segment
  the schema does not define, so neither submitted values nor caller-chosen keys are echoed.
- **SQL injection.** The database is reached with parameterised statements only; the few
  statements built from text use fixed column lists or table names from the schema. Record
  contents are validated by the `OutcomeRecord` contract before they reach the store.
- **The learning routes.** The setting is a `CalibrationSettings` contract within the
  4096-byte body limit. A change starts the account's fit in the background after a 2 s pause,
  and no sooner than 10 s after its previous fit, one fit at a time for all accounts, so repeated
  changes cost one fit, not one each; a failed fit, or one that cannot read the log, is retried after 60 s, doubling up to 30 minutes, never
  in a loop. When the database itself cannot be opened, migrated or backed up, the store answers
  503 at once for 60 s (doubling up to 30 minutes); a request may try once early, at most every
  10 s. Records cannot drive the fit to numbers that are not finite: every number of seconds in
  a record lies within one day, impossible outcomes are left out, the fit works in log space, and
  a state that is not finite or not within its bounds is refused.
  Each account's latest fit is stored (`fits`, derived from its own outcomes only), deleted
  with the account, and checked again the same way when it is read back after a restart.
- **Path traversal.** Path parameters are outcome ids (`^[A-Za-z0-9_-]{1,64}$`) and random ids
  of passkeys, sessions, accounts and links (`^[A-Za-z0-9_-]{16,64}$`). The app's files are
  served by Starlette's `StaticFiles` from `SPRINTER_STATIC_DIR`.
- **Oversized requests.** Each method and route has a body limit (`sprinter_api/limits.py`):
  64 KiB for search and re-estimate, 16 KiB for an outcome and for the passkey finish routes,
  8 KiB for the profiles, 16 KiB for the favourites, 26 MiB for an outcome import, 4096 bytes
  for every other request. A
  `Content-Length` above the limit gets 413 before the body is read; the guard also counts the
  bytes actually read, chunked bodies included.
- **Memory.** `compose.yaml` limits the api container to 3 GB (`mem_limit: 3g`) and the worker
  to 4 GB (`4g`). With buses nationwide (a 5-day snapshot of 11.47 million stop events), the
  engine host measured outside a container on macOS (physical footprint; `docs/deploy.md`,
  "Memory with buses") holds about 800 MiB warm, about 1,050 MiB with a realtime timetable, at
  most 1,350 MiB while the next overlay's timetable is built next to it, and at most 1,913 MiB
  during the nightly switch to a new snapshot; the worker's snapshot build of the same five days
  peaked at 2.5–2.8 GiB resident on the same machine. In the container, with buses nationwide
  and the 3 GB limit, 30 accounts of 20,000 outcomes each stayed at or below 2,151 MiB
  (`docker stats`; the cgroup's `memory.peak` at most 2,268 MiB, no OOM event) through their
  fits, 30 searches at once, a new realtime overlay every 20 s, a reload while searching, and an
  import with exports and searches (`docs/deploy.md`, "Memory"). What a client can make the API hold is
  bounded by the request body limits, two engine slots (one per account), at most 4 calibrated
  engines, one published realtime timetable (and one being built) and the overlay reader's caps
  (below).
- **The realtime overlay (worker → API).** The worker turns OVapi's realtime feeds (third-party
  data) into `/data/runtime/overlay.arrow` and replaces the file atomically about once a minute.
  The API reads it in a background thread when its modification time, size or inode changed
  (compared every 5 s), never during a search, and treats it as untrusted (`read_overlay`,
  `sprinter_data/realtime/overlay_file.py`):
  - a regular file only: it is opened without blocking and checked on the open descriptor, so a
    FIFO (which would block the reader thread) or another special file is refused at once;
  - one read of at most 64 MiB + 1 byte; a larger file is refused;
  - before any record batch is decoded: the schema and the header (from the file's footer, and
    the same schema at the start of its stream; the schema metadata at most 64 KiB in all, so
    no header is parsed from an oversized value), and, from the metadata alone of the schema
    message and of each record batch message, metadata version V5 and no message custom
    metadata (Arrow inflates a V4 message whose custom metadata names a codec,
    `ARROW:experimental_compression`), no compressed body (`BodyCompression`; the worker
    compresses nothing, and a compressed body would be inflated before any other check), at
    most 64 batches and 2,000,000 rows (all trips of a busy weekday morning updated at every
    stop give about 0.55 million rows for 3 hours), and as many batches as the footer lists;
    only the messages checked are decoded;
  - then Arrow's full validation of every buffer (string offsets, UTF-8) before any column is
    read, no null where the contract allows none, each trip's rows together and its stops in
    order, and delays within −3,600 to 86,400 s.
  A refused file, or one whose realtime timetable cannot be built, leaves the overlay published
  before in use (marked as not refreshed), or planned times; a search never fails because of
  live data. A realtime timetable is sized by the snapshot (about 250 MiB on the nationwide one,
  up to about 330 MiB with platform changes and cancellations, measured outside a container on
  macOS), and the API holds only the published one and, while it is built, the next.
- **The line delay model (worker → API).** The worker fits `/data/models/line-delay-model.arrow`
  from its realtime archive (third-party data, decision R5) and replaces it atomically. Only
  lines of the GTFS feed's metro, tram and bus routes and stop ids of its `stops.txt` reach it,
  each 1–128 bytes without `|`. The API reads it when its modification time or size changed
  (compared every 30 s), as part of a new engine, never during a search (`read_line_model`,
  `sprinter_data/delays/line_file.py`), with the overlay's checks (`sprinter_data/arrow_ipc.py`,
  above) before anything is decoded:
  - a regular file only, one read of at most 128 MiB (the model of a synthetic national network
    of 347,130 entries is 49 MB);
  - from the footer: the schema metadata at most 64 KiB in all (checked before the header is
    parsed), the header against `LineDelayModel`, the schema against the contract's table for
    the header's bins, at most 64 record batches;
  - from each message's metadata alone: version V5, no custom metadata, no compressed body, and
    at most 1,500,000 rows, counted batch by batch, so nothing is inflated or allocated for a
    file that is refused (a 54 KiB file that would inflate to 1.1 GiB is refused at its first
    batch);
  - then Arrow's full validation of every buffer, the bin edges exactly
    `LINE_BIN_EDGES_S` (the contract's), no null where the contract allows none, every level,
    mode and bucket from its list, a stop and a bucket exactly at the levels that have one,
    counts not negative and summing to `n`, `n` at least the header's `min_samples`, and the
    keys strictly increasing (so each once).

  It keeps the counts and keys as numpy arrays, no Python object per entry (47 MiB for 347,130
  entries). A refused file, or any failure while reading or indexing it, means no line model:
  those changes stay unknown, the timetable stays in service, and the log names the kind of
  failure (the exception's type) only. The writer writes only the contract's bin edges, through
  a uniquely named temporary file it renames, and removes its own temporary files that a killed
  write left behind (older than an hour).
- **Requests the app makes by itself.** While the results or an option are on screen and an
  option still leaves ahead, the app asks the search again every minute
  (`web/app/src/live/auto-refresh.ts`), one search request per page. A search holds at most six
  pages (the first answer and five presses of "Earlier" or "Later", `MAX_PAGES` in
  `web/app/src/domain/pages.ts`), and a refresh asks again only the pages that still hold an
  option leaving at or after now. After a failed refresh the next automatic attempt waits 60 s,
  or the server's `Retry-After` when that is longer, so by itself one open screen sends at most
  six searches a minute, within the account's 30. After a refresh the server refuses for its
  rate (429), the app stops refreshing by itself until a refresh asked for with Refresh works or
  a new search is made.
  Each tab or phone of an account refreshes on its own; the per-account limit bounds them
  together.
- **Secret leakage.** Secrets live only in `.env` (gitignored, `.dockerignore`d, never in the
  image), are `SecretStr` in code, and are never logged or sent to the client. Nothing reaches
  a `VITE_*` variable. The session token reaches the browser only in the HttpOnly cookie.
- **Container escape / tampering.** Non-root user (uid 10001), read-only root filesystem,
  all capabilities dropped, `no-new-privileges`, base images pinned by digest, dependencies
  locked (`uv.lock`, `package-lock.json`), npm install scripts disabled in the image build.
  Only the API joins NPM's network; nothing publishes a host port.
- **Upstream etiquette as a security property.** OVapi: <= 1 request per feed per minute,
  conditional GET, User-Agent with contact, backoff on 429 (`Retry-After`, otherwise from 2 up
  to 30 minutes). NS: server-side only, within the server-wide budget of calls per minute; on
  429 the client waits for `Retry-After` and retries a bounded number of times. NDOV Loket (NS
  IFF): never from the containers; only the maintainer command `make ns-change-times`
  (`sprinter_data/ns/iff.py`) downloads it:
  - over HTTPS only (redirects included), conditionally, with a generic User-Agent (no contact
    details), without proxy, `.netrc` or `SSL_CERT_*` settings from the environment, verifying
    TLS with certifi's certificates;
  - `Accept-Encoding: identity` (any other `Content-Encoding` is refused), at most 64 MiB into
    memory. A 300 s deadline is checked before every request (redirects included), when each
    response's headers arrive and after every chunk of the body as it arrives; while a status
    line and headers arrive, only the 30 s read timeout per read applies;
  - it reads only the `stations.dat` member, stored or deflated (bzip2 and LZMA members are
    refused: zipfile would decompress whole blocks before any limit), at most 2 MiB
    uncompressed and at most 100 times its compressed size, never extracted to disk, every
    record validated;
  - the file it writes (`data/official/ns-change-times.csv`, synced to disk, then renamed into
    place) holds no cell a spreadsheet could read as a formula: names come from an allowlist
    that cannot start with `= + - @`, and comment lines hold no comma, semicolon or tab (the
    IFF description keeps only the characters a name may hold, the ETag must be a plain quoted
    tag without `,` or `;`, and Last-Modified is reformatted before they are written).

- **Favourites and settings.** `PUT /api/favourites` replaces the account's whole list (at most
  20, each from–to pair once, station ids of at most 100 characters `A–Z a–z 0–9 : . _ -`); a
  label is at most 40 code points without surrounding spaces, without control, format,
  private-use or unassigned characters (bidirectional overrides, zero-width characters and
  noncharacters among them), without the invisible Hangul fillers and blank Braille pattern,
  and with at most 2 combining marks on one character; the app shows it as text. Station ids
  the timetable does not have are kept and answered as unavailable. The same rules apply to the
  station aliases file. Writing favourites or settings counts against the account's 60 changes
  per minute, reading them (and the station options) against its 120 reads.
- **Timetable feed data.** The GTFS-NL feed comes from a third party (OVapi), and the snapshot
  builder (`sprinter_data/snapshot/build.py`) treats it as untrusted:
  - stop-area names become complex names and other names, which `/api/station-options` returns
    as names and `aliases`. A name must pass the rules of the station aliases file
    (`usable_name`: plain text as above, 1–60 code points); one that fails, or a missing one,
    leaves its stop area without a name (it joins no stop area by name, and a complex it
    represents is named by its stop-area id, with every character outside `A–Z a–z 0–9 : . _ -`
    replaced by `_` and at most 100 characters; the results screen shows a station id only in
    that form, "Unknown station" otherwise). A complex keeps at most 10 other names, the first
    by name. The build report lists the stop areas without a usable name and counts the other
    names left out;
  - a route's short name (a ride's line), a trip's headsign, its product (`trip_long_name`),
    its train number and a platform's code reach every search's lookup and the app's labels.
    Each must be plain text as above, of 1–24 code points for a line, 1–60 for a headsign or a
    product and 1–16 for a platform code, and a train number 1–6 ASCII digits (`feed_texts`);
    any other value is null (a platform without a code; a realtime platform change names a
    platform by its code, so a code left out is never matched), and the build report counts the
    distinct values left out. The app shows them as text;
  - merging stop areas compares each one only with those in its own and the eight neighbouring
    cells of a 400 m grid, and the build fails when more than 1,000 stop areas lie in one such
    neighbourhood, or a stop area has no finite position, so the work grows linearly with the
    feed;
  - `read_snapshot` (`sprinter_data/snapshot/arrow_io.py`), which the API, the worker and every
    tool use, rejects a snapshot whose files do not match the manifest's sha256, whose tables
    differ from the contract's schema, that holds a null in a column the contract declares
    non-nullable (Arrow records nullability without enforcing it), or whose row references are
    out of range. The writer checks the same before it writes.

## Location

The app may ask the phone for its position, to offer the nearest stop and the nearest train
station (decision D26). The position is used on the phone only: the app picks them from the
coordinates in `GET /api/station-options` and sends only the chosen station's id, like a station
picked by hand. No
request carries a position, and the server neither asks for nor stores one. The browser asks the
person first; `Permissions-Policy: geolocation=(self)` keeps any other origin (an embedding page,
which `frame-ancestors 'none'` refuses anyway) from asking.

## Logging and privacy

- Logs are technical only: method, **route template** (`/api/outcomes/{outcome_id}`, never the
  id itself), status, duration; upstream path and status. Never request bodies, query strings,
  cookies, tokens, keys, recovery codes, credentials or usernames. Account events log a fixed
  text ("account created") and passkey refusals the class of the failure only. An error no
  route handles becomes a 500 `ApiError` (`{"detail": "internal error", "code": "failed"}`);
  the log line names the exception class and the route template only, with no traceback,
  because exception messages (pydantic's and the WebAuthn library's included) can hold request
  content.
- uvicorn's access log is off (it would log query strings), and the `httpx`, `httpcore`,
  `httpx2`, `httpcore2` and `uvicorn.access` loggers are capped at WARNING because httpx and
  httpx2 log full request URLs (NS query strings name trains and dates). httpx2 is the client
  of Starlette's test client (a development dependency); the server's upstream calls use httpx.
  NS Virtual Train puts the train and station in its path: Sprinter's NS client logs, and names
  in its errors, the path's template (`/virtual-train-api/api/v1/trein/{number}/{station}`)
  instead.
- The audit log holds time, actor id, action and target id. The admin view adds the usernames of
  accounts that still exist; it never holds journeys, outcomes or addresses.
- Anything that identifies a journey travels in a request body (`POST /api/search`,
  `/api/reestimate`, `/api/coach`, `/api/live`, `/api/outcomes`, `PUT /api/favourites`), never
  in a URL, so it
  does not show up in NPM's access log either. The fit logs counts only. The identifiers in URLs are random ids
  (outcome records, passkeys, sessions, accounts, links) and the audit page's `before` number.
- The server keeps search requests and results in memory only while answering. Every `/api`
  answer without its own caching rule carries `Cache-Control: no-store`.
- Container logs rotate (10 MB x 3). The realtime archive, its day summaries and the line delay
  model hold public transit data only.

## Residual risks

- A stolen, unlocked phone with a live session reads and exports that account's data until the
  session ends or is revoked from another device (or by an admin). Adding a passkey, new
  recovery codes and deletion still need the phone's passkey.
- Recovery codes written down or stored carelessly are as good as a passkey for one recovery
  each. Regenerating them invalidates the old set.
- Sign-up tells whether a username is taken (bounded by the sign-up option limit).
- The worker and the API share the `sprinter-data` volume, both with write access. The API's
  checks of the overlay, the snapshot and the line delay model guard against faulty or hostile
  feed data that passes through the worker, not against a compromised worker, which could also
  change `sprinter.db`.
- Two accounts searching without pause can keep both engine slots busy, so other accounts'
  searches wait and may get 503 `busy`. With sign-up `open`, one person can create those
  accounts (3 per address per hour, 20 a day overall). The admin can set sign-up to `invite` or
  `closed` (decision D17) and disable the accounts.
- A request cancelled while its engine call runs would give back its slot and its account's
  turn while the call goes on in its thread, so more calls could run than there are slots. No
  route handler is cancelled today: Starlette and uvicorn do not cancel a handler when its
  client disconnects, and no middleware does.
- Data is not encrypted at rest: anyone who can read the `sprinter-data` volume (or a backup of
  it) can read `sprinter.db`. Deleted accounts and outcomes stay in pre-migration copies
  (`sprinter.schema<version>.db`) until those are deleted by hand, and in volume backups for as
  long as those are kept. Delete the copy once the new version runs well (`docs/deploy.md`).
- A pre-migration copy also holds the session hashes, passkeys, recovery codes, roles and
  disabled flags of its moment. Putting it back undoes every change since: ended sessions work
  again, removed passkeys and used recovery codes return, disabled or demoted accounts are
  restored and deleted accounts come back. `docs/deploy.md` describes rolling back from schema
  4 to 3 in place instead; after a copy is put back, end all sessions and redo the deletions.
- An admin can read account metadata (usernames, activity days, counts), disable, delete and
  issue recovery links for any account; a recovery link an admin issues can take over that
  account. The audit log records it, but an admin is trusted.
- NPM terminates TLS; traffic between NPM and the API on the Docker network is plain HTTP.
- Challenges (and the key that signs them), failure counts and rate-limit windows live in one
  API process's memory: a restart ends pending ceremonies and resets the per-address windows
  and lockouts (the database caps on sign-up hold).
- The NS quota is not published; the budgets of NS calls per minute are settings
  (`SPRINTER_LIVE_NS_CALLS_PER_MINUTE`, `SPRINTER_COACH_NS_CALLS_PER_MINUTE`), not derived from
  NS's terms. Live data and coach advice share the one key, so their budgets add up.
- A coach-advice request names the itinerary's trains to NS (train number and station, from the
  server); NS sees which trains this server asks about, not who asked.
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
