/**
 * Browser-test helpers: a stand-in for the Sprinter server on `/api/*` (Playwright routes), fed
 * with the recorded answer `data/fixtures/snapshots/sample-search.json`, plus small UI steps.
 *
 * Routes registered later take precedence, so a spec can still answer one path itself (for
 * example `/api/live`). Most specs block service workers and route on the page; a spec that keeps
 * the service worker routes on the browser context, which also sees requests that pass through
 * the service worker.
 */
import { readFileSync } from 'node:fs';
import type {
  CalibrationSettings,
  CalibrationView,
  OutcomeExport,
  SearchRequest,
  SearchView,
  StationOption,
  StatusView,
  StoredOutcome,
} from '@sprinter/contracts';
import { expect, type BrowserContext, type Page } from '@playwright/test';

export const TOKEN = 'e2e-device-token-0123456789';

export const SAMPLE = JSON.parse(
  readFileSync(
    new URL('../../../data/fixtures/snapshots/sample-search.json', import.meta.url),
    'utf8',
  ),
) as SearchView;

/** Monday 14 December 2026, 07:55 Amsterdam: five minutes before the sample's departure. */
export const SAMPLE_NOW = SAMPLE.query.departAfter - 300;

export const STATIONS: StationOption[] = [
  ...Object.values(SAMPLE.lookup.complexes)
    .filter((c) => c !== undefined)
    .map((c) => ({ id: c.id, name: c.name, code: c.iffCode })),
  { id: 'stoparea:asd', name: 'Amsterdam Centraal', code: 'asd' },
].sort((a, b) => a.name.localeCompare(b.name, 'nl'));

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

/** The sample's results, as an answer to `request`. */
export function sampleFor(request: SearchRequest): SearchView {
  return {
    ...SAMPLE,
    query: {
      ...SAMPLE.query,
      from: request.from,
      to: request.to,
      departAfter: request.departAfter,
      profile: request.profile,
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

export interface FakeServer {
  readonly requests: { readonly method: string; readonly path: string; readonly body: unknown }[];
  readonly outcomes: Map<string, StoredOutcome>;
  /** The answer to a search (default: the sample). */
  search: (request: SearchRequest) => SearchView;
  /** The answer to `GET /api/calibration`; `PUT /api/calibration/settings` changes its settings. */
  calibration: CalibrationView;
}

/** Answers `/api/*` like the Sprinter server, for the device token `TOKEN`. */
export async function fakeServer(
  target: Page | BrowserContext,
  now = SAMPLE_NOW,
): Promise<FakeServer> {
  const server: FakeServer = {
    requests: [],
    outcomes: new Map(),
    search: sampleFor,
    calibration: NOTHING_LEARNED,
  };
  await target.route('**/api/**', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body: unknown = req.postData() === null ? null : req.postDataJSON();
    server.requests.push({ method: req.method(), path, body });
    if (req.headers()['authorization'] !== `Bearer ${TOKEN}`) {
      await route.fulfill({ status: 401, json: { detail: 'unauthorised' } });
      return;
    }
    const item = /^\/api\/outcomes\/([A-Za-z0-9_-]{1,64})$/.exec(path)?.[1];
    const key = `${req.method()} ${item === undefined ? path : '/api/outcomes/{id}'}`;
    switch (key) {
      case 'GET /api/status':
        return route.fulfill({ json: status(now) });
      case 'GET /api/station-options':
        return route.fulfill({ json: STATIONS });
      case 'POST /api/search':
        return route.fulfill({ json: server.search(body as SearchRequest) });
      case 'POST /api/reestimate':
        return route.fulfill({ json: null });
      case 'GET /api/outcomes':
        return route.fulfill({
          json: [...server.outcomes.values()].sort((a, b) => b.record.at - a.record.at),
        });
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

/** Enter the device token in Settings, as you would once on a new phone. */
export async function enterToken(page: Page): Promise<void> {
  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('textbox', { name: 'Device token' }).fill(TOKEN);
  await page.getByRole('button', { name: 'Save token' }).click();
  await expect(page.getByText('A device token is saved.')).toBeVisible();
  await page.getByRole('link', { name: 'Search' }).click();
}

/** Schiedam Centrum → Utrecht Centraal, leave now, default profile. */
export async function searchSchiedamToUtrecht(page: Page): Promise<void> {
  await page.getByLabel('From', { exact: true }).fill('schied');
  await page.getByRole('button', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('button', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
}
