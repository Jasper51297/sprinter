# The Sprinter app (PWA)

The app lives in `web/app`. It is an installable web app (PWA): open it once in the phone's
browser and choose "Add to Home Screen", and it starts like a native app. This page describes
what each screen does and the rules behind it.

The app is a thin client of your Sprinter server. It plans nothing itself: every search, every
re-estimate in live mode and every logged outcome goes to the server's API
(`server/src/sprinter_api`, see `docs/engine.md` and `docs/security.md`), which runs the routing
engine, applies its realtime data and stores each account's outcome log and profiles. The app
needs a connection to the server and an account: signed out it shows the sign-in screens, and
without a connection it says so.

## Running it

| Command | What it does |
|---|---|
| `make app` | Builds the app into `web/app/dist`. The API serves a build at `/` when `SPRINTER_STATIC_DIR` points at it; the Docker image builds its own copy. |
| `make e2e` | Builds it and runs the browser tests in a mobile Chromium (Playwright's Pixel 7 profile) against a stand-in for the server, at `http://localhost:4173` (passkeys need a host name, not an IP address). Installs Playwright's Chromium if it is missing. |
| `cd web && npm run dev -w @sprinter/app` | Development server with hot reload. `/api` is forwarded to a local server on `127.0.0.1:8000` (`make serve-api`). |
| `make check` | Also covers the app: lint, types and the unit/component tests. |

## Talking to the server

`web/app/src/engine/` holds the app's whole connection to the server:

- `api.ts`: the four interfaces the screens use. `AppEngine` (status, station options, search,
  re-estimate, coach advice), `OutcomeLog` (list a page, log, set seconds, undo, export, import, what was
  learned),
  `AccountApi` (auth state, sign-up, sign-in, recovery, the claim, step-up, sign-out, passkeys,
  sessions, recovery codes, security events, export, deletion, profiles, favourites and the
  account's settings) and `AdminApi` (the admin routes). Their
  types are the generated contracts from `@sprinter/contracts`.
- `http.ts`: every request. Same origin and relative URLs (`/api/...`), `cache: 'no-store'`,
  `credentials: 'same-origin'`, and a timeout: 40 s for search, re-estimate and coach advice (the server may
  wait up to 20 s for its engine to warm up), 120 s for an import, 15 s for everything else.
  The session is the server's `__Host-sprinter` cookie, which is HttpOnly: the browser sends it
  with every request and the app never reads or writes it. Every `POST`, `PUT`, `PATCH` and
  `DELETE` declares `Content-Type: application/json`, with or without a body (the server answers
  415 otherwise). Only the two claim requests carry an `Authorization: Bearer` header, with the
  device token. Every request that needs a session names the account this tab is signed in with
  in `X-Sprinter-Account` (its random id); the public auth requests (auth state, sign-up,
  sign-in, recovery, the claim) name none, since the auth state is how the app learns whose the
  session is. Redirects are refused (`redirect: 'error'`).
- `passkey.ts`: the browser's passkey dialogs (`navigator.credentials.create` and `.get`). The
  server sends WebAuthn options as JSON; the browser's own converters
  (`PublicKeyCredential.parseCreationOptionsFromJSON`, `parseRequestOptionsFromJSON` and
  `credential.toJSON()`) turn them into the browser's form and back where the browser has them,
  and a small base64url conversion of the binary fields does it where it does not.
- `remote-engine.ts`, `remote-outcomes.ts` and `remote-account.ts`: the interfaces over these
  requests. A passkey ceremony is one call: the server's options, the browser's dialog, the
  answer to the server. Each answer's shape is checked before the screens see it. Ids in URLs
  (outcomes, passkeys, sessions, accounts, links) are checked against the server's id patterns
  before they are sent.
- `session.ts`: wrappers around those interfaces. Any request answering 401 `signed-out` tells
  the app, which shows the sign-in screen; one answering 409 `account-changed` makes the app ask
  who is signed in (see "Tabs"); an account or admin request answering 403 `step-up-required`
  opens the step-up dialog and is tried once more after it, except a new passkey, which needs a
  fresh tap (see "Accounts and signing in").

**Failures in plain words.** Every failure becomes a message the screens show as it is, in the
active language (see "Languages"; the table gives the English wording). The app writes its own
message for each status and error code; only for a code it does not know does it quote the
server's detail, which is English. A failure's message is written when it is read, so a message
on screen follows a change of language.

| Answer | Message |
|---|---|
| network error | "No connection to your Sprinter server." ("Offline: Sprinter needs a connection to your server." when the phone reports it has no network) |
| no answer in time | "No connection to your Sprinter server. It did not answer within 15 s." |
| 502/503/504 without the API's JSON | "No connection to your Sprinter server. The proxy in front of it got no answer." |
| 401 `signed-out` | the sign-in screen, with "You were signed out. Sign in again." |
| 401 or 403 for another reason | the server's reason in plain words: "This passkey was not accepted.", "This account is disabled. Ask the admin of this Sprinter server.", "Only an admin can do this.", "This recovery session can only add a new passkey.", "Sign-up is closed on this Sprinter server.", "Sign-up needs a valid invite link from the admin." |
| 403 `step-up-required` | the step-up dialog |
| 403 `cross-origin` | the server does not expect the address the app is open at (`SPRINTER_PUBLIC_ORIGIN`) |
| 401 `claim-refused` | "Your Sprinter server refused this device token." (the claim) |
| 400 `challenge-expired` | "The passkey request expired. Tap the button to start again." (after five minutes, a server restart between the two halves of a passkey request, or an answer sent twice; the server does not count it as a failed attempt) |
| 415 | "Your Sprinter server refused the format of this request (HTTP 415). Reload the app." |
| 429 `rate-limited` | "Too many requests: try again in 12 s." (from `Retry-After`); the server limits each account's searches, reads, writes, exports and passkey requests |
| 429 `sign-up-limit` | "Too many sign-ups right now: try again in 40 min." |
| 429 `too-many-attempts` | "Too many failed attempts: try again in 15 min." |
| 503 `no-data` / `warming-up` / `busy` | no timetable yet / starting its routing engine / "Your Sprinter server is busy. Try again in a moment." (searches, imports, exports, recovery, passkey requests) |
| 503 `calibration-pending` | what was learned is still being worked out: History and Settings say so and ask again later by themselves (see "Logging outcomes and history") |
| 507 `storage-full` | "Your Sprinter server's storage is full: nothing more can be stored. Tell its admin." |
| 409 `snapshot-changed` | "The timetable on your server was updated after this search. Search again." |
| 409 `outcome-log-full` | "The outcome log on your server is full (20,000 records)." |
| 409 `account-changed` | the app asks who is signed in and switches to that account (see "Tabs") |
| 409 for another reason | "This username is taken. Choose another.", "The server must keep at least one enabled admin.", "This is your only passkey: add another one before removing it.", "An account holds at most 10 passkeys: remove one first." (`passkey-limit`), "This Sprinter server already has its admin account." |
| 404 `not-found` | "This outcome is no longer on your Sprinter server." for an outcome, "This is no longer on your Sprinter server." for anything else |
| 422 | the server's refusal, with the names of the failing fields (`unknown-station`, `invalid-profile`, `username-invalid` and `confirmation-mismatch` have their own wording) |
| the browser's passkey dialog fails | "The passkey request was cancelled or timed out.", "This device already holds a passkey for this account.", "Passkeys do not work at this address. …", or "This browser does not support passkeys. …" |

The app asks for `/api/status` first and only then for the station options and the account's
profiles. It asks again when you press "Try again" and when the phone comes back online after a
failure, except after a refusal (signed out, another refusal, a lockout or another origin): those
wait for "Try again" or a new sign-in, so a refused request never adds failed attempts by
itself.

**What the app keeps on the phone** (IndexedDB database `sprinter`, store `kv`,
`web/app/src/storage/db.ts`): the latest search's answers (its pages: the first answer and those
"Earlier" and "Later" added, at most six, each with the time it arrived; a search saved by an
earlier version, one answer, is read as one page) and the id of the account they belong to, so results and live
mode survive a restart, and the stations of that
account's latest searches (`recentStations`, at most 8 ids). Both are shown again only to that
account, and deleted whenever the server says nobody is signed in (at start, after signing out,
after the session ended by itself, after deleting the account). The phone also keeps the
language chosen in Settings (`language`) and whether the iPhone install hint was dismissed
(`installHint`); these belong to the phone, not to an account. Profiles and
outcomes are on the server, with the account. The single-user app version kept the device
token, the edited profiles and the active profile there (`deviceToken`, `profiles`,
`activeProfile`): the app reads them only for the claim of the first admin account, and deletes
all three after a successful claim or, on any phone, once the server says it has an admin
account. `legacyOwner` names the account that outcomes from an earlier version belong to (see
below). The session cookie is not in IndexedDB and the app cannot read it. The app opens the database at whatever version it
has and never upgrades it.

**Outcomes from an earlier version.** In a database an earlier app version created, an
`outcomes` store holds outcomes logged on the phone. They belong to one account only: the one
this phone's claim created (the claim writes its id as `legacyOwner`). For any other account the
History screen asks first: "This phone holds N outcome(s) logged by an earlier version of
Sprinter, before accounts. They may be someone else's. Nothing is sent unless you choose to."
with "Add them to <username>", which makes that account their owner. For their owner, after the
first successful `/api/status` of a session, the app moves each record the server's contract
accepts with its own
`POST /api/outcomes`, carrying its display names cleaned to the server's limits, and deletes it
from the phone by its key once the server has answered (`web/app/src/domain/legacy-outcomes.ts`).
The store itself stays, empty. A tab still running the earlier version can keep the database open
and keep logging there: nothing waits for it, and what it logs meanwhile moves at the next
attempt. A record the server refuses (422), or one it would refuse (outcomes logged on demo data,
whose trip ids contain spaces), stays on the phone; History offers to download or delete those.
Any other failure stops the move; what was not moved stays, and the app tries again after the
next status answer. The old cache of timetable files an earlier version kept (Cache Storage
`sprinter-data-v1`) is deleted at every start.

## Languages

The app is in Dutch and English (`web/app/src/i18n/`). Every text it shows comes from two
dictionaries, `en.ts` and `nl.ts`, each split into namespaces (`en/search.ts`, `nl/search.ts`,
…; a key starts with its namespace). A screen asks for a text with `t(key, params)`:

- **Placeholders** in a message (`'Saves {time} if you make it'`) are filled from `params`.
  Numbers are formatted for the language ("3,2" and "20.000" in Dutch, "3.2" and "20,000" in
  English; grouping from five digits, so years and seconds stay "2026" and "1234").
- **Plurals** are a message with a form per plural category (`one`, `other`), chosen for the
  `count` parameter with `Intl.PluralRules`.
- **Elements inside a message** (a link, a bold name) go through `<Trans k="…" params={…}>`
  (`i18n/react.tsx`), which puts them in the placeholders' places.
- **Dates and times** use `Intl` with the language's locale (`nl-NL`, `en-GB`), always in
  Amsterdam time: "ma 14 dec" and "Mon 14 Dec", "1 u 05 min" and "1 h 05 min".

The compiler checks the dictionaries: `t` refuses an unknown key and a missing or unknown
parameter, `nl.ts` must have every key of `en.ts` with the same placeholders and the same plural
shape, and every message must be one string literal (a message built with `+` would hide its
placeholders from these checks). Tests check the same at run time and scan the app's source for
words outside the dictionaries (`i18n/no-raw-text.test.ts`: text in JSX, in attributes people
read or hear such as `aria-label` and `placeholder`, string literals placed in JSX, and
sentence-like string literals anywhere). A literal that is not for people can be marked with an
`i18n-ignore` comment on the line above.

**Which language.** The device's: the first entry of `navigator.languages` that is Dutch (`nl`,
`nl-*`) or English (`en`, `en-*`) decides; with neither, English. Settings offers "Automatic",
"Nederlands" and "English"; a choice applies at once, without a reload, and is kept on the phone
(`language`). The app reads it before it draws its first screen. `<html lang>` follows the active
language. The app's root re-renders when the language changes, so texts are never kept in state
or memos: a screen keeps a key, the data or the error itself, and writes the text when it draws.

**The server's explanations.** The server sends each risk driver and each assumption of a
transfer estimate as a code with parameters, next to an English sentence (decision D27). The app
writes them in the active language from the code (`web/app/src/domain/explain.ts`, namespace
`explain`): seconds, percentages and counts formatted for the language, delay-history levels,
path sources and modes in words, times in Amsterdam time; the time of day a delay history or a
learned correction is for (`bucket`) as "on weekdays at peak hours", "on weekdays outside peak
hours" or "at weekends", and "at this time of day" when the server gives none. The maps from code to text cover every
code the contracts list (`RISK_DRIVER_PARAMS`, `ASSUMPTION_PARAMS`), so a code without a text
fails to compile; a code the app does not know at run time (a newer server) is shown with the
server's English sentence. Boarding after the whistle keeps its one sentence everywhere.

**What stays as it is:** station names, train numbers, product names (IC, SPR) and operator
names; usernames, passkey names and favourites' names; the detail of an error code the app does
not know, which is English. Default profile names are shown in the active language while the account's profile still
carries the default English label (`profileLabel` in `domain/profiles.ts`); a label the account
changed is shown as stored. The operator's details in the privacy notice come from the server in
both languages (`operator` in `GET /api/auth/state`).

## Accounts and signing in

Each person has an account on the server (decisions D17–D20, `docs/security.md`). The app's
part is in `web/app/src/auth.tsx` (whether this browser is signed in, and the step-up dialog),
`web/app/src/screens/SignInScreen.tsx`, `AccountScreen.tsx`, `AdminScreen.tsx` and
`PrivacyScreen.tsx`.

**At start** the app asks the server whether this browser is signed in (`GET /api/auth/state`)
and shows "Starting Sprinter…" until it answers:

- signed out: the sign-in screens, without the bottom navigation;
- a recovery session: the screen that adds a new passkey, and nothing else;
- signed in: the app, with "Signed in as <username>" in the header of every screen but live
  mode;
- the server cannot be reached: the app opens with its normal screens, which say so, and asks
  again when the phone comes back online or the first server answer after "Try again" arrives.

**Sign in.** "Sign in with a passkey" asks the server for options
(`POST /api/auth/signin/options`), opens the browser's passkey dialog, which offers the passkeys
this device holds for the site (no username is typed), and sends the answer
(`POST /api/auth/signin/finish`). The server's answer sets the session cookie. The screen links
to sign-up (when the server's sign-up mode is `open` or `invite`), recovery and the privacy
notice. When the server has no admin account and no device token configured, the screen says so
instead.

**Sign up** (`#/signup`, or an invite link `#/invite/<token>`). A username (3–24 letters, digits,
`-` or `_`; capitals are accepted and the server stores the lower-case form; a name on the
server's reserved list, or starting with one of its reserved prefixes, both in the generated
`ACCOUNT_LIMITS`, is refused as "not available" before anything is sent), an optional name
for the passkey (at most 60 characters) and the privacy notice, which can be read in place and
must be accepted. In the `closed` mode the screen says sign-up is closed; in the `invite` mode it
asks for an invite link. The app sends the username and, with an invite, its token in the POST
body (`POST /api/auth/signup/options`), opens the browser's dialog to make a passkey, and sends
the answer with the passkey's name (`…/finish`). The server answers with 8 recovery codes, which
the app shows once with "Copy codes" and "I saved them", then the app opens. The codes stay in
memory only while shown.

**Recovery** (`#/recover`, or a recovery link `#/recover/<token>` from an admin). A username and
one recovery code (`POST /api/auth/recover`), or for a link "Use this recovery link"
(`POST /api/auth/recover/link`). The link screen says the link adds a passkey to the account it
was made for, and to use it only if that account is yours. Either gives a recovery session of 15
minutes, in which the app shows only "Add a new passkey" (with an optional name), headed by
"Recovering the account <username>." with "Not yours? Cancel" and a "Not my account: cancel"
button: anyone with a recovery link for their own account could send it to someone else as an
invite. Adding the passkey (`POST /api/account/passkeys/options` and `…/finish`) ends every other
session of the account, the server answers with a new full session, and the app opens. "Cancel
and sign out" ends the recovery session.

**Link tokens** (invite and recovery) arrive in the URL fragment, which browsers never send to a
server. The first statement of `web/app/src/main.tsx`, before storage, the service worker or any
request, reads them (`web/app/src/link.ts`); so does a listener for later `hashchange` events
(a link pasted into an open tab). Whenever the address is `#/invite/…` or `#/recover/…`, the
current history entry is replaced (`history.replaceState`, never a push) by the route alone,
`#/signup` or `#/recover`, whatever follows the route. The token is the leading run of
characters `A–Z a–z 0–9 _ -` (so a trailing "." or ")" from an e-mail is dropped); when that run
is not 32–64 characters long, the screen says the link is incomplete. The token stays in memory
only, until the sign-up or recovery that uses it succeeds. It is sent only in a POST body, never
in a URL, and never stored or logged. Opened while signed in, a link's token is dropped and the
screen says links are for people who are not signed in.

**The claim of the first admin account.** While the server says it can be claimed (no admin yet
and a device token configured, `claimable`), the sign-in screen is replaced by "Create your admin
account": username, passkey name and the privacy notice as at sign-up, and the device token. A
phone that still holds the single-user app's token uses it (and says so, with "Use a different
token"); otherwise a password field takes it (`autocomplete="one-time-code"`, and the username
field next to it `autocomplete="off"`, so a password manager does not store it as a password),
and it is not stored. The claim sends the token as a bearer token on its two
requests (`POST /api/auth/claim/options` and `…/finish`), with the profiles edited on this phone
(those that differ from the defaults) and the active profile. The server gives the new admin
account the outcome log and learning setting it already holds. After a successful claim the app
deletes the token and those profiles from the phone, notes the new account as the owner of
outcomes an earlier version logged on this phone (`legacyOwner`), and shows the 8 recovery
codes. A refused token (401 `claim-refused`) says "Your Sprinter server refused this device
token." When someone else
claimed the server meanwhile (409 `claim-unavailable`), the app asks the server again and shows
the sign-in screen with "This Sprinter server already has its admin account."

**Step-up.** Adding or removing a passkey, new recovery codes, deleting the account and every
admin request need a passkey check within the last 5 minutes (the server's rule; a sign-in,
sign-up or claim counts as one). When the server answers 403 `step-up-required`, the app shows
the dialog "Confirm it is you", which names the waiting action or actions ("To make new
recovery codes, Sprinter needs a fresh check with your passkey."). "Confirm with passkey" runs
the check (`POST /api/auth/step-up/options` and `…/finish`, with the account's passkeys), and
the waiting request is tried once more. A new passkey is not: the browser makes one only right
after a tap, so the screen says "Passkey check done. Tap the button again to make the new
passkey." The tap on "Confirm with passkey" starts the browser's dialog for the same reason.
Requests that need the check at the same time share one dialog. A failed check can be tried
again in the dialog; "Cancel" ends the waiting requests with "It needs a check with your passkey
first." Requests still waiting after 3 minutes end with "The passkey check was not confirmed in
time. Try again.", and they end too when the signed-in screens close (signed out, another
account).

**Signed out.** Any request that answers 401 `signed-out` (the session expired or was signed out
elsewhere, or the account was disabled or deleted), live mode's polling included, ends the
signed-in screens: the app asks the server again and shows the sign-in screen with "You were
signed out. Sign in again." Whenever the server says nobody is signed in, the latest search is
deleted from the phone. Signing out on purpose (`POST /api/auth/signout`) also returns to the
start.

**Tabs.** The session cookie is shared by every tab of the browser, so signing in or out in one
tab changes the account of all of them. The app keeps up in four ways:

- after this tab signs in or out, signs up, claims, finishes a recovery or deletes the account,
  it tells the other tabs on a `BroadcastChannel` named `sprinter-auth` (the message carries no
  data), and they ask the server who is signed in;
- a tab asks again whenever it becomes visible;
- before saving the latest search it asks again; when the account changed meanwhile, nothing is
  saved and the app switches;
- every request names the account the tab expects (`X-Sprinter-Account`); the server answers
  409 `account-changed` when the session is another account's, and the app asks again.

The signed-in screens are keyed by the account's id: when the account changes, everything held
for the previous one (the search, profiles, lists already loaded) is dropped and loaded again
for the new one.

**Account** (`#/account`, linked from Settings):

- who is signed in, the role and when the account was created; **Sign out**;
- **Passkeys**: name, when added and last used, and whether it is synced to other devices.
  Names are shown without invisible formatting characters (Unicode category Cf, such as
  right-to-left marks), so a name cannot disguise itself. Rename (`PATCH`), remove (asks once
  more; only while there is more than one; step-up), and add one with an optional name (step-up,
  then one more tap). At `ACCOUNT_LIMITS.maxPasskeys` (10) passkeys the screen offers no new one
  and says to remove one first;
- **Where you are signed in**: this browser and every other session, with when it began, was last
  used and ends at the latest; "Sign out there" for one, "Sign out everywhere else" for all
  others. A line says an account has at most `ACCOUNT_LIMITS.maxSessions` (20) sessions and
  that signing in once more ends the oldest;
- **New recovery codes** (asks once more; step-up): 8 new codes, shown once, here; the earlier
  ones stop working;
- **Recent security events** (`GET /api/account/events`, `AccountEventsPage`, newest first,
  "Older events" pages back with `?before=`): what happened to the account's security (account
  created or claimed; passkeys added, renamed or removed; recovery codes and links used;
  sessions signed out; new recovery codes; what an admin did to the account: disabled, enabled,
  role, recovery links created and revoked), each "by you", "by an admin" or "by the server",
  with its time. The use of a recovery link reads "Recovery link (created by an admin) used to
  add a passkey", without an actor: the server names the admin who created the link as its
  actor. Older pages are asked for with the `nextBefore` the server gave, as it is. A line above
  says an admin can create a recovery link for any account and that each use is listed here;
- **Export all my data** (`GET /api/account/export`): one JSON file
  (`sprinter-account-<date>.json`) with the account, passkeys (without keys), sessions,
  profiles, learning setting, outcomes and the audit entries about it;
- **Delete my account**: the username typed again (`POST /api/account/delete`, step-up). The
  server deletes the account and all its data; the app removes the latest search and shows the
  sign-in screen with "Your account and all its data were deleted."

**Admin** (`#/admin`, linked from Settings for admins only; for anyone else the screen says it
is for admins and asks the server nothing). It shows account metadata only, never journeys or
outcomes. The first visit asks for one step-up.

- **Accounts**, newest first: username with tags (admin, disabled, you), created, last day of
  use, and the number of outcomes, passkeys and sessions. For each: Disable or Enable (disabling
  signs the account out everywhere), Make admin or Remove admin, Recovery link, and Delete.
  Disable, Make admin, Remove admin, Recovery link and Delete each ask once more, saying what
  follows (an admin can recover any account; whoever opens a recovery link can add a passkey to
  that account and sign in to it, and its owner sees its use in their security events). Enable
  does not ask. Your own row has no Disable, Delete or Remove admin (the account screen deletes
  your account). The screen's introduction says what a recovery link allows.
- **Links**: "Create invite link", valid for 1, 7 or 30 days, and the open links (invite, or
  recovery for an account; created, valid until, used) with Revoke for unused ones. A new invite
  or recovery link is shown once as a full address (`<origin>/#/invite/<token>` or
  `<origin>/#/recover/<token>`) with "Copy link"; the server keeps only its hash.
- **Accounts never used**: disable or delete, in one go, the user accounts created between two
  Amsterdam dates (both included) that were never used: no outcome logged, no favourite saved
  and the introduction not finished (`POST /api/admin/accounts/bulk`; admins are never
  included). The list above shows outcomes only, so the button and the question before it count
  the accounts that may match ("Disable at most 2 user account(s) never used …"); the answer says
  how many the server changed.
- **Sign-up** (`SignUpView`): the number of accounts against the account cap, the accounts
  created in the last 24 hours against the daily cap, and when each of those two caps last
  refused a sign-up ("never" until it has); who can sign up (anyone with the address, only with
  an invite link, nobody) and the three caps: sign-ups from one address per hour (1–1,000), per
  day all together (1–10,000) and accounts at most (1–100,000).
- **Audit log**, newest first: who did what to which account, and when ("the server" for the
  inactive cleanup, "a deleted account" for one that no longer exists); "Older entries" pages
  back.

**Privacy notice** (`#/privacy`; linked from the sign-in screens and Settings, and readable inside
the sign-up and claim forms). Who runs the server and how to reach them, how long backups are kept
and what the proxy in front of the server logs come from the server's settings
(`SPRINTER_OPERATOR_NAME`, `SPRINTER_OPERATOR_CONTACT`, `SPRINTER_BACKUP_RETENTION`,
`SPRINTER_PROXY_LOGS`, each with an optional `_NL` variant) through `operator` in
`GET /api/auth/state`, shown as plain text in the active language. A text the server does not
send (not set, or the server unreachable) shows as a placeholder in square brackets
(`[operator name]`, `[contact address]`, …; `web/app/src/operator.ts`). The notice says
what the server stores per account and what it does not (journeys searched, e-mail address, real
name, location, analytics), that network addresses are used in memory only for limits, how long
data is kept (the account's inactivity limit and the session lengths come from
`GET /api/auth/state`, the audit entries' period too, `auditDays`),
what an admin can see and do (account details only; disable, delete, and recover any account
with a recovery link, each use listed in the owner's security events), that the account screen
exports and deletes everything, and the safety note: running between
platforms is at your own risk, and Sprinter's bets, chances and walking times are Sprinter's own
estimates, not NS information.

## Screens

The header of every screen except live mode says whether the app reaches your server and how old
its data is: "Timetable: 3 h old · Delays: 7 days old · Station maps: loaded · Live: 40 s old".
Ages are the server's (`ageS`, measured on its clock) plus the time since the answer arrived. The
live part is the realtime status of the latest search, or, before one, what the server would use
now. Instead of the ages it shows "Offline: Sprinter needs a connection to your server." or the
latest connection failure.

### 1. Search

**Favourites** come first, when the account has any (decision D25): one button per favourite
journey, with its name or "From → To"; a tap searches it, leaving now, after the same timetable
check as a typed search. A favourite whose station
is not in the server's timetable is shown but cannot be tapped ("not in the timetable now").
"Edit favourites" opens the favourites screen. With two stations chosen, "Add to favourites"
adds the pair at the end of the list (`PUT /api/favourites` with the whole list); a pair that is
already a favourite says so, and an account holds at most 20 (`FAVOURITE_LIMITS`). When the
favourites cannot be loaded, a line says why and the rest of the screen works; after a read
limit (429) the app asks again by itself once the server's `Retry-After` has passed.

From and to are typed into two station fields; a button between them (⇅, "Swap from and to")
swaps them. Focus keeps the chosen station in the field (a screen reader reads it), selected,
so typing replaces it. Typing shows up to eight matching stations from the server's station list
(`GET /api/station-options`); tap one, or move through them with the arrow keys and take one
with Enter (the field is an ARIA combobox and its list a listbox, so focus stays in the field).
How many stations match is announced to screen readers (the live region is always in the page,
so its first count is read out too). The list holds train stations and metro, tram and bus
stops (each a complex of the server's timetable where some trip lets passengers board or alight,
and served by a mode chosen in Settings: decision D34). Each entry shows the name, the name it matched
in brackets when that is another name ("Stadhuis (Weena)"), and a train station's code ("UT");
a stop that is not a train station shows its modes instead, in the order train, metro, tram,
bus, ferry ("Amsterdam, Leidseplein Tram · Bus"), from the option's `modes`. With nothing typed,
the list shows "Use my location" (where the browser can give a position) and then the stations of
your latest searches (at most 8, newest first; see "What the app keeps on the phone"). A tap on a
field that already has focus opens its list again.

**Use my location** (decision D26, `web/app/src/domain/location.ts`). The browser asks you once
whether Sprinter may use your position; the app asks for it once per tap (a position up to a
minute old will do, within 15 s). The nearest stop served by a chosen mode and the nearest train
station (an option whose `modes` holds rail, when trains are chosen) are worked out on the phone,
from the positions in the station list, skipping stations without a position and those the
server flags
(`nearestExcluded`: stations abroad, RET "Onbekend" stop areas). The field shows the nearest
stop, and a line under it says "Nearest station: Schiedam Centrum, 350 m away." for a train
station, or "Nearest stop: Schiedam, Broersvest, 10 m away." for another stop; then a button
"Use the nearest train station: Schiedam Centrum, 30 m away" puts that station in the field
instead (no button when the nearest stop is a train station, or no train station has a
position). Below the two fields: "Your location stays on this phone: only the station goes to your
Sprinter server." The position is never
stored and never sent; only the chosen station's id goes into the search. A refused position
says "Sprinter may not use your location. Allow it in your browser's settings, or type a
station."; a position that cannot be found, or a browser without one, says so too. This is the
only module that touches `geolocation` (lint refuses any `….geolocation` elsewhere, however it
is reached; `lint-rules.test.ts` checks the rule); the server allows it for the
app's own origin only (`Permissions-Policy: geolocation=(self)`).

Matching (`web/app/src/domain/stations.ts`) compares folded text: accents and apostrophes
removed, other punctuation a space, lower case, and a leading "'s-" dropped ("'s-Hertogenbosch"
is found by "hertogenbosch" and "'s-hertogenbosch"). Matches come in tiers, best first:

1. the station code, exactly ("asd", "ut");
2. the whole name;
3. the start of the name ("utrecht c" → Utrecht Centraal);
4. the start of words of the name, in order, then in any order ("centraal utrecht");
5. the name without spaces starts with the query without spaces ("denhaag");
6. every word matches the start of a word of the name with at most one typo, or two for words
   of 8 letters or more ("schiedm" → Schiedam Centrum); only for words of 4 letters or more. A
   typo is an inserted, missing or changed letter, or two neighbouring letters swapped;
7. the query (3 letters or more) appears anywhere in the name.

A station option carries the other names it is known by (`aliases`): those the server's
`config/station-aliases.yaml` gives, such as "Den Bosch" for 's-Hertogenbosch, then the names
of the metro, tram and bus stop areas merged into the station, such as "Weena" for Stadhuis. A
match on one counts half a tier below the same match on the name, and the list shows the name it
matched in brackets ("Stadhuis (Weena)"). Within a tier, train stations come first, then the
other stops; otherwise the server's order (by name) holds: "schiedam" lists Schiedam Centrum
before the bus stop Schiedam, Broersvest. Each option's folded names are worked out once, when
it is first matched, and kept with it.

**A search that takes a while** (`web/app/src/components/SlowSearchNote.tsx`). While a search
runs, the Search button reads "Searching…"; once it has run for 1.5 s (`SLOW_SEARCH_MS`), a status
line above it says "Searching with buses can take a few seconds." The line is always in the page
(empty until then), so screen readers announce it. Live mode's "Search again" shows the same
line.

**When.** First **Leave at** or **Arrive by** (decision D24). Then a row of chips: **Now** (the
default, only when leaving) searches from the exact current time; **Today**,
**Tomorrow** and each later day the server's timetable covers pick a day, and show an hour and a
minute select (the phone's own wheels) with the minutes in 5-minute steps, 00 to 55. The selects
start at the next 5-minute mark (at 07:52, 07:55; just before midnight, 00:00 on the next day)
and keep their time when another day is tapped; until the hour or minute is chosen by hand, a day
chip starts from the next 5-minute mark of the moment it is tapped. A day the server's timetable
does not cover (Today or Tomorrow) is shown with "(no timetable)" but cannot be chosen. On the
autumn night the clocks go back, 02:00–02:59 happens twice and a picked 02:xx means the first
time (summer time); on the spring night they go forward, hour 02 cannot be chosen, and a day that
would land on it moves to 03 (`domain/departure.ts`). Switching to "Arrive by" while "Now" is chosen
starts the selects an hour ahead, on a 5-minute mark (at 07:52, Today 08:55). Everything is
Amsterdam time (`web/app/src/domain/departure.ts`, `components/TimePicker.tsx`).

Under that is the profile chip row (Relaxed, Brisk, Running, Sprint). A new account starts on
Running (decision M10); the chosen profile is stored with the account
(`PUT /api/profiles/active`), and a refused change is undone with the reason. The Search button
sits at the bottom of the screen, within reach of your thumb.

A search asks `POST /api/search` with at most three changes, your active profile's id (the
server plans with the profile stored under that id) and the modes chosen in Settings (`modes`,
decision D34): leaving, for departures in the hour after
the time (`departAfter`, `SEARCH_LIMITS.defaultWindowS`); arriving, for journeys arriving by the
time that depart in the 3 hours before it (`arriveBy`, `SEARCH_LIMITS.defaultArriveByWindowS`).
A request carries one of the two, never both. A favourite searches with the modes chosen too.

Under the time choice the screen shows which days the server's timetable covers ("Timetable on
your server: Mon 14 Dec – Tue 15 Dec.", from `GET /api/status`; the server's
`SPRINTER_SNAPSHOT_DAYS`, default 5). A departure outside them (Today or Tomorrow when the
timetable does not cover it) is refused with that range before anything is sent, so a search
never quietly finds nothing. With "Now" that only happens when the server has not built a new
timetable for days. When the server's routing engine is not ready (no timetable yet, loading,
starting, failed), a note says so. When the server cannot be reached, the error is shown with a "Try again" button.

### 2. Results

At the top, one line says whether the server applied its live data to this search:

- **"Live delays applied: times include delays, cancellations and platform changes known to your
  server when you searched (live data 40 s old)."** When the server had to use an older overlay
  because it could not read a newer one, the line adds "The server could not refresh it (live
  data unavailable)."
- **"Planned times only (live data unavailable): delays, cancellations and platform changes are
  not included."**, in the warning colour. The reason in brackets is the server's: "live data
  unavailable", "live data is for another timetable" or "live data too old".

**Refreshing by itself.** While the results are visible and an option they show still departs
ahead, the app asks the same question again every 60 s (same stations, departure time, window,
earlier departures, profile and modes; the server uses its current live data), within the
server's rate limits (`web/app/src/live/auto-refresh.ts`). With pages added by "Earlier" or
"Later", it asks again the question of every page that still holds an option leaving at or
after now (`toRefresh` in `web/app/src/domain/pages.ts`; when none does, the first page's), one
request after another, and shows the new answers together once all arrived (a failure keeps them
all as they were); a page whose options have all left keeps its answer and is not asked again.
The minute counts from the oldest answer among the pages it asks again (`answeredAt`). A line
says how fresh the answer is ("Updated 12 s ago. It updates by itself every minute while this
screen is open."). It pauses while the page is hidden and asks at once when the page is shown
again a minute or more after the last answer. After a failure the line says why and the next
attempt by itself waits 60 s, or the server's `Retry-After` when that is longer (a busy server's
`Retry-After: 2` does not make it ask sooner); a refusal (signed out, another account) stops
it. A refresh the server refuses for its rate (429 `rate-limited`), by itself or asked for, stops
it until a refresh asked for with **Refresh** works or a new search is made: the line says "It
does not update by itself after too many requests: press Refresh to update it." Once every
option shown has left, it stops and says so. **Refresh** asks at once.

Each option counts down to its departure: "departs in 7 min" (whole minutes, rounded down; "1 h
04 min" from an hour), "departs now" in its last minute, "departed" afterwards.

Below that come two clearly separate lists, the Sprinter bets first (for an arrive-by search,
see "Arriving by a time" below). Leaving after a time, both lists also hold the departures from
up to 30 minutes before that time that have not left yet (the server's `earlierS` default,
decision M17):

- **Sprinter bets**: the tighter connections an official planner leaves out. The server drops a
  bet that saves no time against an official option (decision M12). Every bet card shows:
  - the time saved if you make it;
  - the slack in seconds and its band (under 30 s, 30–60 s, 1–2 min, 2 min or more), with a
    meter of four dots (●●●● for 2 min or more down to ●○○○ under 30 s). A change whose coach
    advice makes it longer than the time available has the band "does not fit" (○○○○; the
    server's band 4);
  - the bet's chance of making it (`bet.pMake`: the product of the chances of its tight changes
    and of those only an official rule allows, decision M3), or **"Chance unknown"** when
    Sprinter cannot estimate one of them honestly, followed by a line saying why ("Why the chance
    is unknown: …", each such change's first reason once). An unknown chance is never shown as a
    number. The band in brackets uses the server's bands of a chance: high (90 % or more),
    medium (70 % or more) or low. An icon repeats it: ✓ high, ! medium, !! low, ? unknown. The
    words carry the meaning; the icons and their colours repeat it, and screen readers skip them
    (`components/Indicators.tsx`);
  - what missing it costs compared with the official option, or "Cost unknown";
  - the expected saving (chance-weighted gain minus loss), or "Unknown (chance unknown)";
  - a green **Free bet** badge when missing it costs nothing compared with the official option;
  - any safety warning on the way;
  - when a change only works by boarding after the whistle (your profile does not respect it,
    decision M11): "You'd board after the whistle: NS doesn't allow this and the doors may
    already be closing.". This only appears on tight changes in bets; a change that meets NS's
    change time never carries it;
  - the label **"Sprinter estimate — not NS information"**.
- **Official-style options**: the connections an official planner would show, using NS change
  times. One line each: departure → arrival, duration, number of changes, trains.

**Arriving by a time** (decision D24). The top line reads "Arrive by 14 Dec 09:00 · profile
Running · searched departures 05:21–08:21" (the departures the server searched, `result.window`;
they never start before the server's clock). The official-style options are the latest that arrive in time, per number of changes
("No official option arrives in time in the 3 hours before." when there is none). A bet leaves
later than the latest official option and still arrives in time if you make its change:

- its headline is how much later you leave: "Leave 4 min later if you make it"; when no official
  option arrives in time (`savingIfMadeS` null), it says "No official option arrives in time"
  instead, and still shows the chance and what missing it means;
- **If missed** says how late you arrive: "You arrive 12 min late" (the latest fallback's arrival
  minus the deadline, `lateIfMissedS`), "Still on time" when that is zero or less, or "How late is
  unknown";
- **Expected** is the later departure minus how late you would arrive on average: "2 min later on
  average, lateness counted" or "17 s worse on average, lateness counted";
- **Free bet** means missing it still gets you there in time.

An arrive-by answer can be empty for a reason the server names (`result.arriveByEmpty`); the
screen then says it instead of showing the two lists: `past`, "Nothing leaving now or later
arrives by 09:00. Choose a later time, or leave after a time instead." (also when the clock cut
the window and nothing left in it arrives in time), or `unreachable`, "No rides of the modes
chosen in Settings connect these two stations." (decision D34). An empty answer without a
reason shows the lists' own empty lines.
An answer without options has nothing to keep current, so the refresh line says only how fresh
it is.

Both lists are in the server's order: by departure, then arrival, then fewer changes (decision
M17), whatever the chance. With a confidence floor in your profile, the server leaves out bets
with a known chance below it.

**Earlier and later options** (decision M20, `web/app/src/domain/pages.ts`). Above the bets is
an **"Earlier options"** button, below the official options a **"Later options"** button. Each
press is one more search (`POST /api/search`, counted by the server's rate limits like any
search), for the first search's stations, profile, changes and modes, leaving after a time:

- Later: the hour after the last departure considered: the latest departure of an option shown,
  or the end of a leaving-after answer's window when that is later (`departAfter` there,
  `earlierS` 0, `windowS` one hour);
- Earlier: the hour before the first departure considered (the earliest option shown, or the
  start of a leaving-after answer's window): `departAfter` there, `earlierS` one hour and
  `windowS` 0, so the server starts the hour no earlier than its clock (decision M17).

An arrive-by search adds leave-after hours around its options in the same way (its own window
counts only when it has no option). The new answer's options join both lists in departure order
(a page keeps the server's own order; of two options that compare equal, the earlier page's
first), without repeating an itinerary already shown: one with the same trips between the same
platforms (by their ids, so answers from two timetables compare). Each option keeps the answer it
came from: its card, its legs, transfer detail, re-estimates, live mode and coach advice use that
answer's lookup, time mode, profile, snapshot id and moment, so an option added after the server
switched timetables still works. While a page loads, both buttons are disabled and the pressed
one reads "Searching…" (after 1.5 s, the note that searching with buses can take a few seconds).
Under the pressed button a status line says what it found: "4 more options.", "Nothing more
leaves between 09:00 and 10:00." (the hour the server searched), or why the search failed. Once
the server's clock cut an hour that Earlier asked for (or the first answer's window) at or after
the first departure considered, nothing earlier can still be taken: "Earlier options" stays
disabled with "Earlier departures have left." An answer without a window (no rides connect the
stations, or nothing arrives in time) has no buttons. A search holds at most six pages
(`MAX_PAGES`: the first answer and five presses): then both buttons stay disabled and a note
below the lists says "That is as much as one search shows: 5 more hours. Plan a new search for
other times." (Dutch: "Meer laat één zoekopdracht niet zien: 5 uur extra. Plan een nieuwe reis
voor andere tijden."). A search saved with more pages is read with its first six.

Tapping an option opens it leg by leg: each ride with times and platforms, and each change with
its platforms, available time and slack. A rail platform reads "platform 5a", a metro platform
"metro platform", a tram stop "stop A" when GTFS-NL gives it a code and "tram stop" otherwise,
a bus stop "stop B" or "bus stop" (Dutch: "spoor 5a", "metroperron", "perron A", "tramhalte",
"halte B", "bushalte"). A stop served by both tram and bus is a tram stop in the timetable; for
a bus ride, or a change to or from one, it reads as a bus stop (`platformLabel` takes the ride's
mode). A ride reads with its line and where it is going (decision D33; `TripInfo.line`, which
the server gives from GTFS `route_short_name`, for a train only when it holds a digit): "Tram 9 →
Scheveningen Noord", "Metro A → Schiedam Centrum", "Bus 12 → Zeist Busstation", and a train
"Intercity IC37 3718 → Enkhuizen" (its product, line and number), so it can be told apart from
the others at the stop or platform. Without a line a metro, tram or bus is named by its mode
("Bus"), and a train by its product and number ("Intercity 2811 → Groningen"); no arrow without a
headsign. Elsewhere (the official options' list, live mode, logged outcomes) the label is short:
"Tram 9", "Bus 12", "IC37 3718", or "Intercity 2811" for a train without a line. The train
number stays wherever it was shown; live mode and coach advice use it. Every change has a
"Transfer details" button. Tight
changes also show the chance (with the slack and risk icons) and a "Live mode" button, and a
bottom button goes live for the tight change with the least slack. The option counts down to its
departure and refreshes by itself like the results, while its departure is ahead.

**Which coach to ride in** (decision D30, `web/app/src/live/coach.ts`). On opening, the option
asks `POST /api/coach` once, with the itinerary as the search returned it, the search's
`snapshotId`, profile id, deadline and `result.askedAt` (the moment the search measured the age of
live data against). Each change with advice then shows its coach
in short ("coach 3/8"). When the server worked a bet out again from the trains' positions
(`updated`), the option shows the changes, chances and bet of that answer, with the line
"Updated with the train's position." under the estimate label. A change whose estimate uses a
position that is not validated (a stop-board position, or an NS position few platform items
support) shows "Chance unknown" with the reason ("the train's position from the stop boards
(OpenStreetMap) is not yet validated against where trains stop, so the chance is not
estimated"), while its coach advice stays. The answer belongs to the
option as the search returned it: its transfer detail and live mode use the same answer, and a
new answer to the search asks again. A 503 (the server has no NS key) hides the advice without a
word and is not asked again; another failure is tried once more after 5 s and then hides it; a
429 keeps what is shown and tries once more after the server's `Retry-After`. Without advice the
screens look exactly as they do without it.

**The selected option stays selected.** After any new answer to the same question (by itself or
with Refresh), a screen showing one option (the option, its transfer detail or live mode) keeps
showing the same option at its new place in the lists: an option is recognised by its trains
(trip ids) and the stations where it changes, not by its times, which move with delays, or its
place, which the server's ranking may change (`web/app/src/domain/identity.ts`). The address is
replaced, not added to the history. When the new answer no longer has the option, the app goes
back to the results, which say "The option you were looking at is no longer in the results after
the latest update."; it never shows another option in its place.

### 3. Transfer detail

One change, in full:

- the platform pair (for example "platform 6 → platform 14"), and the estimate label on a bet;
- when the change only works by boarding after the whistle (decision M11), the warning
  "You'd board after the whistle: NS doesn't allow this and the doors may already be closing."
  The same sentence appears on the bet card, in the itinerary and in live mode;
- **safety warnings**, in an amber box (often crowded, narrow platform, level crossing over
  train tracks, crosses tram tracks), before the numbers. Sprinter never slows your pace down
  for them (decision M5); a change over a level crossing has an unknown chance, and its risk
  driver says why (decision M21);
- available time, the time you need, the slack with its band and meter, the pace you would need
  on the flat (m/s and km/h), the chance with its risk icon (tight changes only), and the official
  change time (or "Change not allowed by official rules"); with coach advice, the numbers of the
  server's answer worked out from the trains' positions;
- **where to ride**, when the server has coach advice for this change: "Ride in coach 3 of 8,
  counted from the front (front unit)" ("rear unit", "unit 2 of 3"; nothing for a train of one
  unit or when the units' order is not known), "Its nearest door is 12 m from where your path
  leaves the platform.", and where the position comes from: "Position from NS." or "Estimated
  from the stop boards (OpenStreetMap).";
- **where the time goes**: getting off, along the platforms (noted "best door", or "from coach 3
  of 8" with coach advice), walking or
  running, stairs/escalators/lifts, checking out and in (10 s at the ticket gates or card readers
  between two different modes of train, metro, tram and bus, decisions M7, M16 and M19),
  the operator's door-close lead (counted only when your profile respects the whistle, then
  marked "operator rule, never reduced"; otherwise 0 and marked "not counted"), your reserve and
  the learned correction, with the total and its uncertainty (1 σ). The learned correction's note
  says what it rests on, from the estimate's `learned`: "learned from your outcomes: speed ×0.93
  from 24 outcomes; this pair −5 s from 6 outcomes" (the pair's part only when the server learned
  something for it), or "none for this transfer";
- **the way**: each path segment with its length, climb or descent and any warning, and whether
  the path comes from OpenStreetMap, OpenStreetMap checked by hand, or is estimated;
- what the chance depends on (tight changes only), what happens if you miss it (the fallback),
  and every assumption, written in the active language from the server's codes (see
  "Languages").

At the bottom: Live mode (tight changes only) and Log outcome.

### 4. Live mode

A full-screen view meant to be read at arm's length while running:

- a huge **GO**, **TIGHT**, **NO-GO** or **STALE**, on a green, yellow, dark red or grey
  background (all colour pairs have a contrast of at least 7:1; a test checks this);
- beside the verdict, in a framed line, why the change's chance is unknown whatever the live data
  says (rule 7 below);
- a countdown to the moment the doors close (the departure minus the operator's door-close lead),
  shown whatever your whistle setting;
- the currently assigned platform, marked "live", "planned" or "CHANGED": a train's platform by
  its code ("14"), a metro platform, tram or bus stop as the itinerary names it ("stop A");
- on NO-GO, a framed **Fallback**: the train to take instead and when you would arrive; on
  other verdicts the fallback is a single line;
- below: arrival and departure with their delays, the slack, which coach to ride in (one line,
  "Ride in coach 3 of 8, counted from the front (front unit)", when the server has coach advice),
  how old the live data is, whether the screen is being kept on, and the "not NS information"
  label;
- Log outcome and Exit live mode.

While open, the app asks `POST /api/live` every 15 seconds for the trains of the change that
have a train number (with the session cookie and `Content-Type: application/json`, journey only
in the request body) and keeps the screen on with the Screen Wake Lock API. A 401 stops the
polling and shows the sign-in screen ("You were signed out. Sign in again."); a 403 stops the
polling. A 429 (the account's share of the server's NS calls is spent) waits for the
`Retry-After`, keeps the last known data on screen (it turns STALE when it is older than 60 s)
and says "Live data is busy for your account (it shares the NS calls with others); showing the
last known data and asking again in a moment." The operator's door-close lead comes from
`/api/status` (20 s when the server has not answered).

Live mode asks `POST /api/coach` like the option does, and again at most every 2 minutes
(`COACH_EVERY_MS`) while it is open. With advice, the verdict's slack uses your estimate from the
trains' positions.

**After a platform change** the app asks `POST /api/reestimate` for your estimate of the walk to
the new platform, with the search's `snapshotId` and profile id (`web/app/src/live/reestimate.ts`);
with coach advice it also names the two trains (`trainNumbers`, `serviceDate`), so the server
uses the trains' positions it already holds.
Until an estimate arrives the verdict is at best TIGHT. A failure that may pass is tried again,
and the screen says so ("New platform, no new estimate yet: No connection to your Sprinter
server. Trying again in 10 s."):

- no connection, offline, a timeout, a server error or an unreadable answer: after 5 s, then 10,
  20, 40 and at most 60 s, and at once when the phone comes back online;
- 429 and 503 with `Retry-After`: after the seconds the server asks for.

A 401, 403, lockout or 422 is not tried again ("New platform, but no new estimate: …"). When the
server's timetable has changed since the search (409), the screen says "New platform, but no new
estimate: The timetable on your server was updated after this search. Search again." with a
**Search again** button that asks the search's question again and opens the new results.

**The verdict rules**, in order:

1. **STALE** when neither train has a train number, when there is no live data yet, when a train
   is missing from it, when it is more than 60 seconds old, or when a train lists no stop at the
   change station. STALE is never GO, whatever the numbers say.
2. **NO-GO** when either train is cancelled at the station, or boarding has ended: at the
   whistle when your profile respects it, otherwise at the departure itself.
3. If the onward platform changed, the walk is re-estimated for the new platform. Until that new
   estimate exists, or if none can be made, the best possible answer is TIGHT (NO-GO when there
   was not enough time even on the planned platform).
4. Otherwise: negative slack is **NO-GO**; slack under 30 seconds is **TIGHT**; more is **GO**.
   The slack is measured against **your own estimate** for the change (your profile, your
   whistle setting), also on an official option where the itinerary shows NS's change time.
5. If one side has no live data at all (a metro, tram or bus has no train number), the answer is
   at most TIGHT ("One side has no live data (tram, metro or bus): planned times used.").
6. **Whistle warning** (decision M11): when your profile does not respect the whistle and the
   slack is shorter than the operator's door-close lead, or the whistle has already gone, the
   screen shows "You'd board after the whistle: NS doesn't allow this and the doors may already
   be closing." The verdict follows the same profile setting as the search.
7. **Warnings beside the verdict.** The verdict reads the slack only. When the walk of the
   change (your estimate's, or that of the time the change uses) crosses train tracks at a level
   crossing (safety flag `level_crossing`, decision M21), the screen shows "This walk crosses
   train tracks at a level crossing: the barriers may close for the train you're running to.
   Chance unknown." When the change's risk carries `bus-time-approximate` (decision D32), it
   shows "The bus's time at this stop is an estimate: it may leave early. Chance unknown." Both
   come from the search's answer; live mode asks the server for nothing more.

The 30-second GO threshold and the 60-second staleness limit are constants in
`web/app/src/domain/live.ts`.

### 5. Logging outcomes and history

After a transfer, "Log outcome" then one of **Room to spare / Just made it / Missed it**: two
taps, and it is stored on your server (`POST /api/outcomes`). Afterwards you can add how many
seconds you had to spare or missed it by (`PATCH`), or undo (`DELETE`). When the server cannot be
reached, nothing is stored, the screen says why and the choice stays open for another try. When
the server no longer has the outcome (404), setting seconds says so, and undo counts it as
removed. Each record follows the `OutcomeRecord` contract: the transfer, your profile, what
Sprinter predicted (needed, available and the eight terms of the breakdown) and the outcome, with
the names the history list shows (at most 60 characters each, no control characters). The
transfer and the prediction are those of the search. An outcome logged in live mode also records
what live data showed at that moment (`live`): the platform it named for the onward train,
whether that differs from the plan, the available time from the live arrival and departure, the
server's re-estimate of the time needed after a platform change and that estimate's movement
(along the platforms plus the path; both null without one), and the data's age in whole seconds
when you logged it (`age_s`: the logging time minus the fetch time
of the oldest train state used; null without live data). Live mode calls data older than 60 s
STALE. Every record also carries `inbound_arrival`, the inbound train's arrival as the search had
it (the server takes the time of day of the walk from it), and `predicted.personal`: your own
estimate for the transfer with your profile as set (its movement, and getting off plus the
gates), taken from the search's `personalNeeded`, also when the prediction shown was the
official change time; null when your profile has no path there. The server learns from your
estimate, never from default profile values.

The History screen starts with **Where you beat the model** (`GET /api/calibration`): every
station with outcomes, most outcomes first, and under it each platform pair. For each: how your
time on your feet (getting off to the doors) compared with the model's, as the median over the
outcomes where you noted seconds ("8 s faster than the model (median of 5 with seconds noted)",
"about as fast" within 3 s, or "no seconds noted"); the count of outcomes as room to spare / just
made it / missed; and per pair the correction the server learned, per time of day ("−6 s on
weekday peak (from 6.8 outcomes)", or "none yet"). A station where you were faster has a green
edge, slower an amber one. Counts weighted by age have one decimal below 10. A line above the
stations says whether searches use what was learned, that learning is off, that nothing was
learned yet, or that what was learned did not pass its checks (searches then use the model as it
is), and when the server is still learning from a recent change. Lines under it count the
outcomes not used for learning and say why, for example "Not used for learning: 3 outcomes
logged without your profile's estimate." When the summary cannot be loaded, the screen says why
and still shows the list. While the server is still working out what it learned (503
`calibration-pending`), the screen says so ("This updates by itself.") and asks again after the
server's `Retry-After`, at least 2 s, doubling the wait each time up to 30 s; after 6 such answers
it stops and says to look again in a minute (`web/app/src/calibration-view.ts`; Settings does the
same).

Under **Your outcomes**, the History screen lists your records from the server, newest first, a
page at a time (`GET /api/outcomes?offset=&limit=`, `OUTCOME_LIMITS.listPage`, 500 outcomes).
While the latest page came back full, it says "Showing your newest N outcomes." with **Show
older outcomes**, which asks for the next page; it never shows one page as if it were all.
Records without names (imported ones) show the station's name from the station list and the
platform and trip ids.
**Export JSON** downloads the server's export (`GET /api/outcomes/export`); **Import JSON** sends
a file as it is to `POST /api/outcomes/import`, which adds the records whose id is new. The app
refuses a file larger than 26 MiB (the server's limit) or one that is not JSON; every other check
is the server's, and its refusal (422, with the failing field names) is shown. The server learns
from these records (`docs/transfer-model.md`, "How calibration is fitted"); the app only shows
what it learned. The wording lives in `web/app/src/domain/calibration.ts`.

### 6. Profiles and settings

**Profiles**: the four profiles with every personal value editable, within the ranges the server
accepts (`PROFILE_LIMITS` in `@sprinter/contracts`, generated from the `MobilityProfile`
contract): pace on the flat 0.5–8 m/s, stairs up and down 0.1–2 vertical m/s, escalator speed on
top of the belt 0–3 m/s, getting off and your reserve 0–120 s, and an optional confidence floor of
0–100 %. Values outside them are refused with an explanation, and a stored value outside them
falls back to the default, so a profile never makes the server refuse a search. "Reset to
defaults" restores decision M1. The operator's door-close lead itself (20 s for NS) cannot be
edited, but each profile has a switch **"Respect the NS whistle (no boarding in the last 20 s
before departure)"**, off by default (decision M11). Off, Sprinter may suggest a change that only
works by boarding after the whistle, always with the warning above. Official options and
fallbacks always respect the whistle, and their chance is the same whichever way the switch is
set. A stored profile without this setting counts as off. Profiles are stored on the server with
the account (`GET /api/profiles`; saving and resetting send all four with `PUT /api/profiles`),
so they follow the account to another phone. Searches and re-estimates send only the profile's
id. The form appears once the account's profiles have arrived; a save the server refuses says
"Not saved:" with the reason.

**Settings**:

- **language**: "Automatic (English)" (the device's language, named in brackets), "Nederlands"
  and "English", each language's name written in that language. A choice applies at once and is
  kept on this phone (see "Languages"); when the phone cannot store it, the screen says so and
  the language still changes for this visit;
- **"Show the introduction again"**, which opens the first-run walkthrough (see below);
- **modes of transport** (decision D34): a switch per mode the server's timetable holds
  (`TimetableStatus.modes`, in the order Train, Metro, Tram, Bus), all on until the account
  turns one off. The last mode on cannot be turned off ("At least one mode stays on."). A change
  is stored with the account at once (`PUT /api/account/settings` with `excludedModes`: the modes
  left out, so a mode the timetable gains later is on; the server refuses a list that leaves out
  every mode of the timetable in service, 422 naming `body.excludedModes`); a refusal says "Not changed:" with the
  reason and the switches stay as they were. Every search then sends the timetable's other modes
  (`SearchRequest.modes`; when the stored choice would leave none of the timetable's modes, all of
  them), and the station fields, the recent stations and "Use my location" offer only stations a
  chosen mode serves (an option whose `modes` holds one);
- **your account**: who is signed in, and links to the account screen, the admin screen (admins
  only) and the privacy notice;
- **your Sprinter server**: the routing engine's state, when the timetable and the delay history
  were built and how old they are, whether station maps are loaded, the live data a search would
  use now, and the attribution; or why the server could not be reached, with "Try again";
- **learning from your outcomes** (with a server that answers): what the
  server learns and its limits; whether searches use what was learned, from how many of your
  outcomes; the switch **"Plan with what was learned from my outcomes"**
  (`PUT /api/calibration/settings`); your speed factors (the shared one, and each profile with
  outcomes of its own); since when outcomes count, after a reset; how many outcomes were not
  used for learning and why (the same lines as in History); that what was learned did not pass
  its checks, when that happens; and **Reset learning**, which asks once more and then learns only from
  outcomes logged from then on, without deleting any. A change shows at once; when the server
  refuses it, the previous setting comes back with the reason;
- the app version, and an "Install the new version (reloads)" button when one is ready. The app
  never reloads itself, so an update can't interrupt live mode.

**Favourites** (`#/favourites`, from "Edit favourites" on the search screen;
`screens/FavouritesScreen.tsx`): each favourite with its journey, a name field, "Save name", ↑
and ↓ to move it, and ✕ to remove it. A name is optional; before sending, the app checks it as
the server does: at most 40 characters counted as Unicode code points, no spaces at either end,
no control, format (a zero-width joiner among them), unassigned, private-use or invisible filler
characters (U+115F, U+1160, U+2800, U+3164, U+FFA0), and no more than two combining marks in a
row. A name the server still refuses gets its 422 answer, shown as "Not saved:" with the
reason. Each
change sends the whole ordered list (`PUT /api/favourites`, `{favourites: [{fromId, toId,
label}]}`); the server's answer replaces the list, and a refused change says "Not saved:" with
the reason and leaves the list as it was. Favourites are stored with the account on the server,
included in its export and deleted with it.

**First-run walkthrough** (`components/Walkthrough.tsx`). After sign-in, when the account's
settings (`GET /api/account/settings`, asked for with the profiles after the server's status)
say `onboarded: false`, a dialog walks through three
short steps: what a bet is (slack, chance, fallback; never a promise; a Sprinter estimate, not NS
information), live mode (its verdict words in the active language), and picking a mobility
profile (the profile chips). It says "Step 1 of 3"; Skip is on every step and Escape skips; Back,
Next and Done move through it. Done or Skip stores `onboarded: true`
(`PUT /api/account/settings` with only that field: the server changes only the settings a
request names), so the walkthrough appears once per account, on any phone; when
that fails it closes anyway and appears again next time. It never opens in live mode or over the
step-up dialog. Settings can show it again.

Every screen except live mode ends with the attribution: GTFS-NL (CC0), Rijden de Treinen
(CC BY 4.0) and © OpenStreetMap contributors (ODbL). There is no NS logo anywhere.

## The service worker

The service worker (vite-plugin-pwa, Workbox, `web/app/vite.config.ts`) precaches the app shell
only: pages, code, styles and icons. It has no runtime caching and never answers `/api` paths, so
every API answer comes from the server (which sends `Cache-Control: no-store`). Without a network
the app still opens, and its header says "Offline: Sprinter needs a connection to your server."

It is registered from `web/app/src/pwa.ts` in the `prompt` mode: a new version waits. When one
is ready, a banner under the header says "A new version of Sprinter is ready." with "Reload to
update" (and Settings offers "Install the new version (reloads)"). The banner is not shown in
live mode, and the app never reloads by itself, so an update cannot interrupt a run.

**The iPhone install hint.** In Safari on an iPhone or iPad, while the app is not opened from
the Home Screen (`navigator.standalone` and the `display-mode: standalone` media query), a note
above the screens says how to add it there: "Add Sprinter to your Home Screen. In Safari, tap the
Share button, then “Add to Home Screen”. …" It also appears on the sign-in screens, not in live
mode. "Got it" hides it for good on this phone (`installHint`); other browsers never show it
(`components/InstallHint.tsx`).

## Accessibility

- **Themes.** A light theme, and a dark one when the phone asks for it (`prefers-color-scheme`);
  `<meta name="color-scheme">` and the theme colour follow. Every colour is a variable of the
  theme in `web/app/src/styles.css`, and `styles.test.ts` checks every text/background pair in
  both themes: main and muted text, links and the accent at least 7:1, warnings, errors and text
  on coloured badges at least 4.5:1, borders of fields and buttons at least 3:1. Live mode keeps
  its own verdict colours in both themes, each pair at least 7:1. The test also fails on a colour
  written anywhere but a theme variable.
- **Text size.** Sizes are in rem from a root of 112.5 % (18 px at the browser's default), so
  text follows the reader's text size; on iOS the root is the system's text size (Dynamic Type,
  `font: -apple-system-body`). Touch targets are at least 48 px. The layout holds up to 200 %
  text in both languages: long words break instead of widening the page, the navigation's labels
  wrap within five equal columns and the bar grows with them, the fact grids drop to one column,
  and the day chips wrap; a browser test checks every main screen at 200 % in English and Dutch
  (nothing wider than the screen, every navigation link on screen and apart, no bottom button
  covered) and the Dutch navigation at 130 % (`e2e/text-size.spec.ts`).
- **Screen readers.** Every control has a name in the active language (icon-only buttons such as
  the swap button an `aria-label`); `<html lang>` names the language; the header, main content
  and navigation are landmarks, and a "Skip to content" button, first on the page, moves focus to
  the main content. The station fields are comboboxes (see "Search"). Slack and chance are always
  words; their icons and colours only repeat them. Live mode's verdict is a word as well as a
  colour.
- **Dialogs.** The step-up dialog and the walkthrough take focus when they open, mark everything
  behind them `inert` (not focusable, clickable or read out), keep Tab and Shift+Tab inside, move
  focus that still lands outside back in, close with Escape (also while focus is on the page
  itself), and give focus back afterwards to what opened them, or to the main content when that
  is gone (`components/dialog.ts`).
- **Checks.** The browser tests scan the main screens with axe-core in both themes, and in Dutch
  in the dark theme (with a station list open, live mode, account, privacy, settings,
  favourites and sign-in too), and fail on any serious or critical violation (see "Tests").

## Security and privacy

- No secrets in the code or the build; no `VITE_*` variables at all. The session is an HttpOnly
  cookie the app's code cannot read. The device token appears only in a claim: read from the
  phone (where the single-user app left it) or typed in, sent as a bearer token on the two claim
  requests, and then deleted from the phone.
- Recovery codes are shown once and kept in memory only while shown. Link tokens leave the
  address before anything else runs, by replacing the history entry ("Link tokens" above).
- Journeys, usernames, recovery codes and link tokens travel only in POST bodies. The only values
  in URLs are random ids (of an outcome, passkey, session, account or link), checked against the
  server's id patterns before they are sent, and the audit log's and security events' entry
  numbers. A link address shown to an admin is built only from a token of the server's shape.
- Every request that needs a session names the account the tab expects (`X-Sprinter-Account`),
  so a tab never acts for an account another tab signed in with ("Tabs" above).
- The app sends `Content-Type: application/json` on every state-changing request, which a
  cross-site HTML form cannot send (the server's CSRF defence, with `SameSite=Strict` and its
  origin check).
- The built page carries a strict Content-Security-Policy in a meta tag: scripts, styles,
  workers and connections only from the app's own origin, nothing inline. The server sends its
  own CSP header on every response, which adds `frame-ancestors 'none'` (see
  `docs/security.md`).
- No third-party servers, fonts or CDNs; no analytics. The phone's position is used only on the
  phone, to find the nearest station, and is never stored or sent (`domain/location.ts`).
- Everything shown is escaped by React; the code never inserts raw HTML (lint enforces this).
- Server answers are shape-checked before use, every text the screens show included (usernames,
  passkey names, link tokens); live answers are validated against the `LiveResponse` contract.
- A screen that throws while drawing shows "Something went wrong in the app. Reload to try
  again." with a Reload button (`components/ErrorBoundary.tsx`), never the error's text.

## Tests

- **Unit and component tests** (`npm test` in `web/`; `make test` and `make check` run them with
  coverage). The screens run against a fixture `AppEngine` that answers with the recorded server
  answer `data/fixtures/snapshots/sample-search.json` (Schiedam Centrum → Utrecht Centraal,
  Monday 14 December 2026 08:00, Running) and, for an arrive-by question,
  `data/fixtures/snapshots/sample-arrive-by.json` (the same journey arriving by 09:00, asked at
  05:00; also written by `make codegen`); a station list with positions, aliases and one
  flagged RET "Onbekend" stop area (`test/stations.ts`); an in-memory `OutcomeLog`; and in-memory
  accounts (`memoryAccounts`: signed in as a user unless a test says otherwise, with the server's
  session, recovery-only and step-up rules, passkeys, sessions, profiles, favourites with the
  server's rules, the account's settings (the walkthrough seen unless a test says otherwise), the
  claim and the admin routes; `web/app/src/test/`).
  That log answers 404 for an unknown id and adds only new ids on import, as the server does,
  but validates nothing; the server's record rules are tested on the server, and the app's own
  copy of them (`acceptedRecord`) in `domain/outcome.test.ts`. The screen tests cover search →
  results → transfer → log → history; signed out, the sign-in screen and a sign-in taking effect
  without a reload; connection failures, "Try again", and no automatic retry after a lockout; the
  realtime texts and Refresh; the timetable days; live mode GO → NO-GO → STALE, the re-estimate
  with the search's `snapshotId`, its retries (backoff, `Retry-After`, back online, none after a
  refusal), the 409 "Search again" and the sign-in screen when live polling finds the session
  ended; the live context of an outcome logged in live mode, with the age of stale data; results
  in the order the server sends them; the whistle warning; profiles stored on the server (all
  four sent on save, the stored labels and active profile shown, a refused save or switch said),
  their ranges; settings; export and import through the server; and what was learned
  (`screens/calibration.test.tsx`): History's summary, the Settings switch and reset (with a
  refusal), the learned correction's note, and the inbound arrival in a logged outcome. The
  in-memory `OutcomeLog` answers `/api/calibration` with a view the test chooses.
- **Earlier and later options, modes and lines**: the pages of one search merged in departure
  order without repeats, the span they considered, the next page's request (never before the
  server's clock), a page asked again, the cap of six pages and which pages a refresh asks again
  (`domain/pages.test.ts`); the buttons on the results screen, disabled while a page loads, what
  a press found or why it failed, an added option asking coach advice with its own answer's
  snapshot, the pages across a restart and a refresh, both buttons disabled with the note after
  five presses (in English and Dutch), and a refresh that leaves out a page whose options have
  all left (`screens/more-options.test.tsx`); the modes in Settings, stored with the account, at
  least one on, a refusal said, each search naming the modes chosen and the station picker
  offering only stations they serve (`screens/modes.test.tsx`); ride labels with lines for every
  mode in both languages (`domain/present.test.ts`).
- **Tabs, links and sessions** (`screens/sessions.test.tsx`, `link.test.ts`): a link token
  gone from the address before the first request, never pushed into the history (going back
  never finds it), with a trailing "." dropped, an incomplete one said, and one opened while
  signed in dropped; a recovery session naming the account and its "Not my account" way out;
  another tab's change of account (a search made after it not saved under the old account, a
  message on the channel, the tab coming back into view, a 409 `account-changed`), with nothing
  loaded for the old account left on screen; the account named to the HTTP layer; the latest
  search deleted after a session that ended by itself and when the app starts signed out; the
  step-up dialog naming its action, a waiting request dropped after its time or when the screens
  close, and a new passkey that needs a fresh tap; the claim's "Use a different token", its
  token field not remembered, and a server claimed meanwhile; the single-user leftovers deleted
  once an admin exists; security events with who did them; the privacy notice on what an admin
  can do; passkey names without formatting characters; the error boundary.
- **Pages, limits and a busy server** (`screens/limits.test.tsx`): History a page at a time
  ("Show older outcomes" while a page came back full, gone after a short or empty page); what was
  learned while the server works it out (the waits, giving up after 6 answers, the view once it
  comes); the passkey limit and the session cap note; reserved usernames refused before sending;
  the audit period from the server in the privacy notice; the admin's sign-up view and the bulk
  action with its count.
- **Accounts** (`screens/accounts.test.tsx`): sign-in and its failures; sign-up with its checks,
  the privacy notice and the recovery codes shown once; the `closed` and `invite` modes, with the
  invite token leaving the address and reaching the server; recovery by code and by link, the
  recovery session's passkey and its cancel; the claim with the phone's token and edited
  profiles (deleted afterwards) and with a typed token (a refused one said, never stored); the
  leftover token deleted once an admin exists; any signed-out answer leading to the sign-in
  screen; a saved search shown to its own account only; a server unreachable at start; the
  step-up dialog (the request tried once more, cancel, a failed check tried again); the account
  screen (rename, add, remove, sessions, new codes, export, delete with the username, sign-out
  forgetting the latest search); the admin screen (one step-up for its first requests, metadata
  only, disable, invite and recovery links shown once as full addresses, sign-up settings with
  their ranges, the audit log and its older entries, closed to a user); the privacy notice's
  placeholders, retention and safety note; a link opened while signed in.
- **The server connection** (`engine/remote-engine.test.ts`, `engine/remote-outcomes.test.ts`,
  `engine/remote-account.test.ts`), against a mocked `fetch`: request methods, paths, headers and
  bodies; no `Authorization` header except on the two claim requests; `Content-Type:
  application/json` on every state-changing request, a `DELETE` or `POST` without a body
  included; the passkey ceremonies (options, dialog, finish) and that nothing more is sent when
  the dialog fails; only server ids in URLs; and the message for every failure in the table
  above (network error, offline, timeout, proxy error, 401, 403, 415, each 429, each 503, 409,
  404, 413, 422, 500, unreadable answers, a refused or locked-out device token).
- **Passkeys and sessions** (`engine/passkey.test.ts`, `engine/session.test.ts`): base64url;
  options and credentials converted with and without the browser's converters; the passkey
  dialog's failures in plain words and a browser without passkeys; the signed-out notice; the
  step-up run once with one more try, a cancelled step-up, and other failures passed through.
- **Storage and old outcomes** (`storage/db.test.ts`, `domain/legacy-outcomes.test.ts`,
  `storage/old-caches.test.ts`): a database left by an earlier version is read and its records
  are moved one by one with their display names, each deleted from the phone only after the
  server answered; the database version never changes; with a tab of the earlier version holding
  the database open and logging a record during the move, nothing waits and that record stays
  for the next attempt; a failure keeps what was not moved; records the server refuses stay
  until you delete them; another account than their owner is asked first and gets nothing
  unless it says yes; the old data cache is deleted.
- **Languages, search and comfort** (`i18n/*.test.ts`, `domain/stations.test.ts`,
  `domain/departure.test.ts`, `domain/recents.test.ts`, `screens/search.test.tsx`,
  `screens/refresh.test.tsx`, `screens/comfort.test.tsx`, `screens/language.test.tsx` and a
  Dutch test per group of screens): the device's language and the choice in Settings, kept on
  the phone and applied at once, `<html lang>`; both dictionaries with the same keys,
  placeholders and plural shapes, no key defined twice, and no words outside them in the app's
  source; plurals, numbers, dates and durations per language; failure messages that follow a
  change of language; station matching (codes, "'s-", accents, aliases, word starts, typos,
  "utrecht c" first, train stations before other stops) and the combobox's arrow keys; a stop
  labelled with its modes; the note after 1.5 s of searching, with fake timers; the picker's
  5-minute steps, its start at
  the next mark (also across midnight), days and DST; "Now" sending the exact time; swap; recent
  stations per account, removed at sign-out; countdowns, the refresh every 60 s with fake timers,
  its pause while hidden, the wait of at least a minute after another failure (longer with
  `Retry-After`) while Refresh asks at once, its stop after a rate limit
  until Refresh works or a new search, its stop after the last departure,
  and the selected option kept after a refresh; the update banner, the install hint (which
  browsers, once, dismissed for good), the step-up dialog's focus, and the skip link.
- **Arrive by, favourites, location, explanations and the walkthrough**
  (`screens/arrive-by.test.tsx`, `screens/favourites.test.tsx`, `screens/location.test.tsx`,
  `domain/location.test.ts`, `domain/explain.test.ts`, `screens/walkthrough.test.tsx`): the
  arrive-by toggle without "Now", its start an hour ahead, the request with `arriveBy` and the
  3-hour window (also on Refresh), and its wording ("Leave 4 min later", "You arrive 12 min late",
  "Still on time", "No official option arrives in time") in both languages; favourites searched
  in one tap, added once, at most 20, a gone station not tappable, renamed, reordered and removed
  with the whole list sent, a refused change said, names checked before sending; the nearest
  stop and the nearest train station from a stand-in position (a bus stop first, the station's
  button, no button when the nearest stop is the station, in Dutch too), flagged and
  position-less stations skipped, distances, the position in no request, a refused or missing position said, from the keyboard too, and nothing
  offered without a position; a station found by an alias; every risk-driver and assumption code
  written in both languages, an unknown code shown in the server's English, and the whistle
  sentence kept, and any code with a missing or renamed parameter or a value the app has no word
  for shown in the server's English instead of breaking the screen; the time of day from the
  bucket; a refreshed answer without the option on screen going back to the results with a
  notice (from the option, its transfer detail and live mode); arrive-by answers empty for a
  reason (`past`, `unreachable`) and the searched window; days without a timetable not offered,
  the timetable checked before a favourite's search, a day starting from the next mark of the
  moment it is tapped, and both nights the clocks change; the dialog making the app behind it
  inert; the station field keeping its station on focus and its live region in place; the lint
  rule on the position however it is reached; the walkthrough once per account (Done and Skip store it, a failed save closes
  it anyway), its focus and Escape, in Dutch, its profile step, never in live mode, and Settings
  showing it again.
- **Browser tests** (`make e2e`), against the production build and a stand-in for the server on
  `/api/*` that answers with the same sample and keeps the server's session rules (the HttpOnly
  `__Host-sprinter` cookie, 401 without it, 415 without the JSON content type, 409
  `account-changed` when `X-Sprinter-Account` names another account than the session's): another
  tab's sign-in with another account and this tab switching to it; a recovery link's token
  leaving the address (going back leaves the app); passkey sign-up,
  sign-out and sign-in without a username, and the claim with the device token left in
  IndexedDB, all with Chromium's virtual authenticator (CDP `WebAuthn`, discoverable credentials,
  user verification), the stand-in checking each answer's challenge, origin and ceremony type and
  at sign-in the credential and user handle; a search (the request body, the results); "Later
  options" adding the next hour to the lists, and a mode turned off in Settings stored with the
  account and left out of the next search (`more.spec.ts`); realtime
  in a result (live data 20 s old and a delayed arrival, then planned times after Refresh); signed
  out, the sign-in screen with nothing asked but the auth state; no connection, then "Try again";
  with the service worker
  in control, real `/api` answers pass it and none lands in Cache Storage, and offline the shell
  opens and says it needs the server instead of showing earlier answers; an outcome logged and
  shown in History; "where you beat the model" in History and the learning switch in Settings
  against a stand-in `/api/calibration`; live mode GO → NO-GO with the fallback → STALE against a
  simulated `/api/live`,
  with the clock under test control; an installable web app manifest; a Dutch phone (`nl-NL`)
  seeing Dutch, searching in Dutch and switching to English in Settings, and an English phone
  (`en-US`) switching to Dutch, each kept across a reload; the time picker sending Amsterdam time
  for a day and a time in 5-minute steps and the exact time for "Now"; the light and dark themes
  following the phone; an arrive-by search (the request without `departAfter`, the later
  departure and the lateness if missed); favourites (one tap searches leaving now, the chosen
  pair added, renamed and removed, each `PUT` with the whole list); "Use my location" with the
  position allowed (`context.setGeolocation`: the nearest stop, a bus stop, then the nearest
  train station from its button, and no request carrying the position) and refused; the walkthrough once (`PUT /api/account/settings`, gone after a
  reload, and an axe scan of the open dialog); and an axe-core scan (`@axe-core/playwright`, WCAG
  2.0–2.2 A and AA rules) of the search screen, results, an option, its transfer detail,
  Favourites, History, Profiles, Settings and the sign-in screen, in both themes, and in Dutch in
  the dark theme, failing on any serious or critical violation; and every main screen at 200 %
  text in English and Dutch (`e2e/text-size.spec.ts`). The tests also check
  that the browser reports no CSP violations, that no request carries an `Authorization`
  header outside the claim, and that every request needing a session names the account while
  the public auth requests name none.
