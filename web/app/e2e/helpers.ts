/**
 * Browser-test helpers: a stand-in for the Sprinter server on `/api/*` (Playwright routes), fed
 * with the recorded answer `data/fixtures/snapshots/sample-search.json`, plus small UI steps.
 *
 * The stand-in keeps the server's session rules: a session is the `__Host-sprinter` cookie
 * (HttpOnly, set by the stand-in's answers or put in the browser up front for a signed-in
 * start), every route but the public auth routes answers 401 `signed-out` without it, and every
 * state-changing request without `Content-Type: application/json` answers 415. A request whose
 * `X-Sprinter-Account` names another account than the session's answers 409 `account-changed`
 * (as when another tab signed in with another account).
 *
 * Routes registered later take precedence, so a spec can still answer one path itself (for
 * example `/api/live`). Most specs block service workers and route on the page; a spec that keeps
 * the service worker routes on the browser context, which also sees requests that pass through
 * the service worker.
 */
import { readFileSync } from 'node:fs';
import {
  DEFAULT_PROFILES,
  PROFILE_ORDER,
  type AccountSettings,
  type AccountSettingsUpdate,
  type AuthState,
  type Favourite,
  type FavouriteView,
  type CalibrationSettings,
  type Itinerary,
  type CalibrationView,
  type MobilityProfile,
  type OutcomeExport,
  type ProfileId,
  type SearchRequest,
  type SearchView,
  type StationOption,
  type StatusView,
  type StoredOutcome,
} from '@sprinter/contracts';
import { expect, type BrowserContext, type Page, type Route } from '@playwright/test';
import { stationOptions } from '../src/test/stations.ts';

/** The app's origin in the browser tests: passkeys need a host name, not an IP address. */
export const ORIGIN = 'http://localhost:4173';
/** The device token the stand-in accepts for the claim. */
export const TOKEN = 'e2e-device-token-0123456789';
/** The stand-in's session cookie value (the shape of a server session token). */
export const SESSION = 's'.repeat(43);
export const COOKIE = '__Host-sprinter';

export const SAMPLE = JSON.parse(
  readFileSync(
    new URL('../../../data/fixtures/snapshots/sample-search.json', import.meta.url),
    'utf8',
  ),
) as SearchView;

/** The same question arriving by 09:00, recorded by `make codegen`. */
export const SAMPLE_ARRIVE_BY = JSON.parse(
  readFileSync(
    new URL('../../../data/fixtures/snapshots/sample-arrive-by.json', import.meta.url),
    'utf8',
  ),
) as SearchView;

/** Monday 14 December 2026, 07:55 Amsterdam: five minutes before the sample's departure. */
export const SAMPLE_NOW = (SAMPLE.query.departAfter ?? 0) - 300;

/** Stations with their positions, other names and the nearest-station flag. */
export const STATIONS: StationOption[] = stationOptions(
  Object.values(SAMPLE.lookup.complexes).filter((c) => c !== undefined),
);

/**
 * The sample's bet most tests open: the one with the best chance (08:59 → 09:42, a free bet,
 * 79 %). Bets come in departure order (decision M17), so it is the last of the four.
 */
export const BEST_BET: number = (SAMPLE as SearchView).result.aggressive.reduce(
  (best: number, it: Itinerary, i: number, all: Itinerary[]) =>
    (it.bet?.pMake ?? -1) > (all[best]?.bet?.pMake ?? -1) ? i : best,
  0,
);

export function status(now: number): StatusView {
  return {
    snapshotId: SAMPLE.snapshotId,
    timetable: {
      source: 'network',
      builtAt: now - 3 * 3600,
      ageS: 3 * 3600,
      validFrom: null,
      validTo: null,
      serviceDates: ['20261214', '20261215'],
      modes: ['bus', 'metro', 'rail', 'tram'],
    },
    stations: { source: 'network', builtAt: null, ageS: null },
    delays: { source: 'network', builtAt: now - 7 * 86400, ageS: 7 * 86400 },
    doorCloseLeadS: { rail: 20, metro: 20 },
    attribution: ['Timetable: GTFS-NL by OVapi, from NDOV Loket data, CC0-1.0.'],
    engineState: 'ready',
    engineReady: true,
    serverTime: now,
    realtime: { kind: 'planned', reason: 'unavailable' },
    overlayAsOf: null,
    calibration: {
      learning: 'on',
      inUse: false,
      outcomesUsed: 0,
      effectiveOutcomes: 0,
      updating: false,
    },
  };
}

/** The sample's results (the arrive-by sample's for an `arriveBy` request), as an answer to
 * `request`. */
export function sampleFor(request: SearchRequest): SearchView {
  const arriveBy = request.arriveBy ?? null;
  const view = arriveBy === null ? SAMPLE : SAMPLE_ARRIVE_BY;
  return {
    ...view,
    deadline: arriveBy,
    query: {
      ...view.query,
      from: request.from,
      to: request.to,
      departAfter: arriveBy === null ? (request.departAfter ?? null) : null,
      arriveBy,
      profile: DEFAULT_PROFILES[request.profileId],
      // As the server: 30 min of earlier departures unless the request names them (decision
      // M17), and the modes the request chose (decision D34).
      earlierS: arriveBy === null ? (request.earlierS ?? 1800) : 0,
      windowS: request.windowS ?? view.query.windowS,
      modes: request.modes ?? null,
    },
  };
}

/** `/api/calibration` of a server that has learned nothing yet. */
export const NOTHING_LEARNED: CalibrationView = {
  settings: { enabled: true, learnFrom: null },
  inUse: false,
  refused: false,
  updating: false,
  fittedAt: SAMPLE_NOW,
  outcomes: 0,
  outcomesUsed: 0,
  effectiveOutcomes: 0,
  leftOut: [],
  overall: { profileId: null, factor: 1, outcomes: 0, effectiveOutcomes: 0 },
  profiles: [],
  stations: [],
};

export interface FakeRequest {
  readonly method: string;
  readonly path: string;
  readonly body: unknown;
  readonly headers: Record<string, string>;
  /** A public auth route (no session needed). */
  readonly public: boolean;
}

export interface FakeServer {
  readonly requests: FakeRequest[];
  readonly outcomes: Map<string, StoredOutcome>;
  /** The answer to a search (default: the sample). */
  search: (request: SearchRequest) => SearchView;
  /** The answer to `GET /api/calibration`; `PUT /api/calibration/settings` changes its settings. */
  calibration: CalibrationView;
  /** What `GET /api/auth/state` says besides the account. */
  auth: Omit<AuthState, 'account' | 'recoveryOnly' | 'stepUpUntil'>;
  profiles: { profiles: MobilityProfile[]; active: ProfileId };
  /** The account's favourites, as `GET /api/favourites` lists them. */
  favourites: FavouriteView[];
  /** `GET /api/account/settings` (default: the walkthrough was seen). */
  settings: AccountSettings;
  /** The account the session cookie belongs to (another tab may change it). */
  account: AuthState['account'] & object;
  /**
   * Answers a route the stand-in does not know (passkey ceremonies in a spec); return false to
   * leave it to the stand-in.
   */
  extra: (route: Route, request: FakeRequest) => Promise<boolean>;
}

export const ACCOUNT = {
  id: 'acct0001abcdefghijklmnop',
  username: 'rider',
  role: 'user',
  createdAt: SAMPLE_NOW - 30 * 86400,
  lastSeenAt: SAMPLE_NOW - (SAMPLE_NOW % 86400),
} as const;

/** The header that names the account the app expects. */
export const ACCOUNT_HEADER = 'x-sprinter-account';

const PUBLIC = new Set([
  'GET /api/auth/state',
  'POST /api/auth/signup/options',
  'POST /api/auth/signup/finish',
  'POST /api/auth/signin/options',
  'POST /api/auth/signin/finish',
  'POST /api/auth/recover',
  'POST /api/auth/recover/link',
  'POST /api/auth/claim/options',
  'POST /api/auth/claim/finish',
]);
const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/** The `Set-Cookie` of a session, as the server sends it; `null` ends it. */
export function sessionCookie(value: string | null): string {
  return value === null
    ? `${COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict`
    : `${COOKIE}=${value}; Path=/; Max-Age=15552000; Secure; HttpOnly; SameSite=Strict`;
}

/**
 * Puts a session cookie in the browser, as after a sign-in. A `__Host-` cookie must be Secure
 * and set for an https URL; Chromium sends Secure cookies to http://localhost too.
 */
export async function signIn(context: BrowserContext): Promise<void> {
  await context.addCookies([
    {
      name: COOKIE,
      value: SESSION,
      url: 'https://localhost',
      secure: true,
      httpOnly: true,
      sameSite: 'Strict',
    },
  ]);
}

/**
 * Answers `/api/*` like the Sprinter server. `signedIn` (default true) puts a session cookie in
 * the browser first.
 */
export async function fakeServer(
  target: Page | BrowserContext,
  now = SAMPLE_NOW,
  options: { signedIn?: boolean } = {},
): Promise<FakeServer> {
  const context = 'context' in target ? target.context() : target;
  if (options.signedIn !== false) {
    await signIn(context);
  }
  const server: FakeServer = {
    requests: [],
    outcomes: new Map(),
    search: sampleFor,
    calibration: NOTHING_LEARNED,
    auth: {
      signUp: 'open',
      claimable: false,
      inactiveDays: 548,
      sessionIdleDays: 30,
      sessionMaxDays: 180,
      auditDays: 365,
      operator: { name: null, contact: null, backupRetention: null, proxyLogs: null },
    },
    profiles: { profiles: PROFILE_ORDER.map((id) => DEFAULT_PROFILES[id]), active: 'running' },
    favourites: [],
    settings: { onboarded: true },
    account: { ...ACCOUNT },
    extra: async () => false,
  };
  await target.route('**/api/**', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body: unknown = req.postData() === null ? null : req.postDataJSON();
    const headers = await req.allHeaders();
    const cookies = (headers['cookie'] ?? '').split(/;\s*/);
    const session = cookies.includes(`${COOKIE}=${SESSION}`);
    const item = /^\/api\/outcomes\/([A-Za-z0-9_-]{1,64})$/.exec(path)?.[1];
    const key = `${req.method()} ${item === undefined ? path : '/api/outcomes/{id}'}`;
    const request: FakeRequest = {
      method: req.method(),
      path,
      body,
      headers,
      public: PUBLIC.has(key),
    };
    server.requests.push(request);
    if (UNSAFE.has(req.method()) && headers['content-type'] !== 'application/json') {
      return route.fulfill({
        status: 415,
        json: { detail: 'must be application/json', code: 'unsupported-media-type' },
      });
    }
    if (!session && !PUBLIC.has(key)) {
      return route.fulfill({ status: 401, json: { detail: 'signed out', code: 'signed-out' } });
    }
    const expected = headers[ACCOUNT_HEADER];
    if (session && !PUBLIC.has(key) && expected !== undefined && expected !== server.account.id) {
      return route.fulfill({
        status: 409,
        json: { detail: 'the session belongs to another account', code: 'account-changed' },
      });
    }
    if (await server.extra(route, request)) {
      return undefined;
    }
    switch (key) {
      case 'GET /api/auth/state': {
        const state: AuthState = {
          ...server.auth,
          account: session ? server.account : null,
          recoveryOnly: false,
          stepUpUntil: null,
        };
        return route.fulfill({ json: state });
      }
      case 'POST /api/auth/signout':
        return route.fulfill({ status: 204, headers: { 'Set-Cookie': sessionCookie(null) } });
      case 'GET /api/profiles':
        return route.fulfill({ json: server.profiles });
      case 'PUT /api/profiles':
        server.profiles = { ...server.profiles, ...(body as { profiles: MobilityProfile[] }) };
        return route.fulfill({ json: server.profiles });
      case 'PUT /api/profiles/active':
        server.profiles = { ...server.profiles, active: (body as { active: ProfileId }).active };
        return route.fulfill({ json: server.profiles });
      case 'GET /api/favourites':
        return route.fulfill({ json: { favourites: server.favourites } });
      case 'PUT /api/favourites': {
        const list = (body as { favourites: Favourite[] }).favourites;
        server.favourites = list.map((f) => ({
          fromId: f.fromId,
          toId: f.toId,
          label: f.label ?? null,
          available: true,
        }));
        return route.fulfill({ json: { favourites: server.favourites } });
      }
      case 'GET /api/account/settings':
        return route.fulfill({ json: server.settings });
      case 'PUT /api/account/settings': {
        // The server changes only the settings the update names.
        const update = body as AccountSettingsUpdate;
        server.settings = {
          onboarded: update.onboarded ?? server.settings.onboarded,
          excludedModes: update.excludedModes ?? server.settings.excludedModes ?? [],
        };
        return route.fulfill({ json: server.settings });
      }
      case 'GET /api/status':
        return route.fulfill({ json: status(now) });
      case 'GET /api/station-options':
        return route.fulfill({ json: STATIONS });
      case 'POST /api/search':
        return route.fulfill({ json: server.search(body as SearchRequest) });
      case 'POST /api/reestimate':
        return route.fulfill({ json: null });
      case 'POST /api/coach':
        // As a server without an NS key answers (a spec answers it itself for coach advice).
        return route.fulfill({
          status: 503,
          json: { detail: "coach advice needs the server's NS key", code: 'not-configured' },
        });
      case 'GET /api/outcomes': {
        // One page, newest first, as the server answers it.
        const query = new URL(req.url()).searchParams;
        const offset = Number(query.get('offset') ?? '0');
        const limit = Number(query.get('limit') ?? '500');
        const all = [...server.outcomes.values()].sort((a, b) => b.record.at - a.record.at);
        return route.fulfill({ json: all.slice(offset, offset + limit) });
      }
      case 'POST /api/outcomes': {
        const stored = body as StoredOutcome;
        server.outcomes.set(stored.record.id, stored);
        return route.fulfill({ status: 201, json: stored });
      }
      case 'PATCH /api/outcomes/{id}':
      case 'DELETE /api/outcomes/{id}': {
        const found = server.outcomes.get(item ?? '');
        if (found === undefined) {
          return route.fulfill({
            status: 404,
            json: { detail: 'no outcome with this id', code: 'not-found' },
          });
        }
        if (req.method() === 'DELETE') {
          server.outcomes.delete(item ?? '');
          return route.fulfill({ status: 204 });
        }
        const spare = (body as { spare_s: number | null }).spare_s;
        const updated = { ...found, record: { ...found.record, spare_s: spare } };
        server.outcomes.set(item ?? '', updated);
        return route.fulfill({ json: updated });
      }
      case 'GET /api/calibration':
        return route.fulfill({ json: server.calibration });
      case 'PUT /api/calibration/settings': {
        const settings = body as CalibrationSettings;
        server.calibration = { ...server.calibration, settings };
        return route.fulfill({ json: settings });
      }
      case 'GET /api/outcomes/export': {
        const file: OutcomeExport = {
          format_version: 1,
          exported_at: now,
          app_version: 'sprinter-server e2e',
          records: [...server.outcomes.values()].map((o) => o.record),
        };
        return route.fulfill({ json: file });
      }
      default:
        return route.fulfill({ status: 404, json: { detail: 'Not Found' } });
    }
  });
  return server;
}

/** Collects Content-Security-Policy violations reported by the browser. */
export function watchCsp(page: Page): string[] {
  const violations: string[] = [];
  page.on('console', (msg) => {
    if (/Content Security Policy/i.test(msg.text())) {
      violations.push(msg.text());
    }
  });
  return violations;
}

/** Wait until the signed-in app shows the search screen. */
export async function appReady(page: Page): Promise<void> {
  await expect(page.getByRole('heading', { name: 'Plan a journey' })).toBeVisible();
}

/**
 * Every request the app made: no bearer token outside the claim, JSON on every change, and the
 * expected account named on every request that needs a session.
 */
export function expectCleanRequests(requests: readonly FakeRequest[]): void {
  for (const r of requests) {
    if (!r.path.startsWith('/api/auth/claim/')) {
      expect(r.headers['authorization'], `${r.method} ${r.path}`).toBeUndefined();
    }
    if (r.public) {
      expect(r.headers[ACCOUNT_HEADER], `${r.method} ${r.path} names no account`).toBeUndefined();
    } else {
      const named = r.headers[ACCOUNT_HEADER] ?? '';
      expect(/^[A-Za-z0-9_-]{16,64}$/.test(named), `${r.method} ${r.path} names the account`).toBe(
        true,
      );
    }
    if (UNSAFE.has(r.method)) {
      expect(r.headers['content-type'], `${r.method} ${r.path}`).toBe('application/json');
    }
  }
}

/** Schiedam Centrum → Utrecht Centraal, leave now, default profile. */
export async function searchSchiedamToUtrecht(page: Page): Promise<void> {
  await page.getByLabel('From', { exact: true }).fill('schied');
  await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
}
