// @vitest-environment node
import { readFileSync } from 'node:fs';
import type { RealtimeOverlay } from '@sprinter/contracts';
import { DEFAULT_PROFILES, type Query } from '@sprinter/engine';
import { describe, expect, it } from 'vitest';
import { checkManifest, DATA_URLS, type CacheLike, type FetchLike } from '../data/loader.ts';
import { createAppEngine, withDeviceToken, type DataSources } from './select-engine.ts';

// The cross-language contract sample written by Python (make codegen), served like the API does.
const SAMPLE = new URL('../../../../data/fixtures/snapshots/contract-sample/', import.meta.url);
const manifestText = readFileSync(new URL('manifest.json', SAMPLE), 'utf8');
const manifest = checkManifest(JSON.parse(manifestText));
const files = new Map(
  manifest.files.map((f) => [
    DATA_URLS.snapshotFile(manifest.snapshot_id, f.file),
    new Uint8Array(readFileSync(new URL(f.file, SAMPLE))),
  ]),
);
const TOKEN = 'device-token-for-tests';

function memoryCache(): CacheLike {
  const map = new Map<string, Response>();
  return {
    match: (url) => Promise.resolve(map.get(url)?.clone()),
    put: (url, res) => {
      map.set(url, res);
      return Promise.resolve();
    },
  };
}

/** A fake same-origin API: 401 without the right bearer token, like sprinter_api. */
function api(seen: string[] = [], overlay: () => Promise<Response> = noOverlay): FetchLike {
  return (url, init) => {
    const auth = new Headers(init?.headers).get('Authorization');
    seen.push(`${url} ${auth ?? '-'}`);
    if (auth !== `Bearer ${TOKEN}`) {
      return Promise.resolve(new Response('', { status: 401 }));
    }
    if (url === DATA_URLS.snapshotManifest) {
      return Promise.resolve(new Response(manifestText));
    }
    const bytes = files.get(url);
    if (bytes !== undefined) {
      return Promise.resolve(new Response(bytes.slice()));
    }
    if (url === DATA_URLS.stations) {
      return Promise.resolve(new Response('[]'));
    }
    if (url === DATA_URLS.overlay) {
      return overlay();
    }
    return Promise.resolve(new Response('', { status: 503 })); // no delay model yet
  };
}

function noOverlay(): Promise<Response> {
  return Promise.resolve(new Response('{"detail":"no realtime overlay yet"}', { status: 503 }));
}

function sources(
  token: string | null,
  fetchFn: FetchLike = api(),
  overlayTimeoutMs?: number,
): DataSources {
  const cache = memoryCache();
  return {
    fetch: fetchFn,
    openCache: () => Promise.resolve(cache),
    deviceToken: () => Promise.resolve(token),
    ...(overlayTimeoutMs === undefined ? {} : { overlayTimeoutMs }),
  };
}

// The contract sample's IC 3570: Utrecht Centraal 14:34 → Amsterdam Centraal 15:00 (11 Dec 2026).
const T_1400 = 1796994000;
const PLANNED_ARRIVAL = 1796997600;
const QUERY: Query = {
  from: 'stoparea:ut',
  to: 'stoparea:asd',
  departAfter: T_1400,
  windowS: 3600,
  profile: DEFAULT_PROFILES.running,
  maxTransfers: 3,
};

/** IC 3570 five minutes late into Amsterdam, as the worker would publish it. */
function delayedOverlay(over: Partial<RealtimeOverlay> = {}): RealtimeOverlay {
  return {
    format_version: 1,
    as_of: T_1400 - 40,
    snapshot_id: 'contract-sample-v1',
    sources: [],
    trips: [
      {
        trip_id: 'T_IC3570@20261211',
        cancelled: false,
        stops: [
          {
            seq: 2,
            arrival_delay_s: 300,
            departure_delay_s: null,
            actual_platform_code: null,
            skipped: false,
          },
        ],
      },
    ],
    ...over,
  };
}

const serve = (overlay: RealtimeOverlay) => () =>
  Promise.resolve(Response.json(overlay, { headers: { ETag: '"o1"' } }));

describe('createAppEngine', () => {
  it('runs the real engine on the downloaded snapshot when a device token is set', async () => {
    const seen: string[] = [];
    const engine = await createAppEngine(0, sources(TOKEN, api(seen)));
    const status = await engine.status();
    expect(status.demo).toBe(false);
    expect(status.snapshotId).toBe('contract-sample-v1');
    expect(status.timetable.source).toBe('network');
    expect(status.stations.source).toBe('network');
    expect(status.delays.source).toBe('missing');
    expect(status.doorCloseLeadS).toEqual({ rail: 20, metro: 20 });
    expect((await engine.stations()).map((s) => s.name)).toContain('Utrecht Centraal');
    expect(seen.every((line) => line.endsWith(`Bearer ${TOKEN}`))).toBe(true);
  });

  it('falls back to clearly marked demo data when nothing was ever downloaded', async () => {
    const engine = await createAppEngine(0, sources(null));
    expect((await engine.status()).demo).toBe(true);
  });
});

describe('realtime overlay in searches', () => {
  const arrivals = (view: { result: { baseline: readonly { arrival: number }[] } }) =>
    view.result.baseline.map((b) => b.arrival);

  it('applies the overlay: a delayed train changes the result', async () => {
    const seen: string[] = [];
    const engine = await createAppEngine(0, sources(TOKEN, api(seen, serve(delayedOverlay()))));
    const view = await engine.search(QUERY, { now: T_1400 });
    expect(arrivals(view)).toEqual([PLANNED_ARRIVAL + 300]);
    expect(view.realtime).toEqual({
      kind: 'live',
      asOf: T_1400 - 40,
      ageS: 40,
      notRefreshed: null,
    });
    expect(seen).toContain(`${DATA_URLS.overlay} Bearer ${TOKEN}`);
    // Without a clock nothing is asked and nothing applied.
    const plain = await engine.search(QUERY);
    expect(arrivals(plain)).toEqual([PLANNED_ARRIVAL]);
    expect(plain.realtime).toEqual({ kind: 'planned', reason: 'not-requested' });
  });

  it('ignores an overlay for another timetable snapshot', async () => {
    const other = serve(delayedOverlay({ snapshot_id: 'tt2027_20261214' }));
    const engine = await createAppEngine(0, sources(TOKEN, api([], other)));
    const view = await engine.search(QUERY, { now: T_1400 });
    expect(arrivals(view)).toEqual([PLANNED_ARRIVAL]);
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'mismatch' });
  });

  it('ignores an overlay whose as_of is more than 10 minutes old', async () => {
    const old = serve(delayedOverlay({ as_of: T_1400 - 601 }));
    const engine = await createAppEngine(0, sources(TOKEN, api([], old)));
    const view = await engine.search(QUERY, { now: T_1400 });
    expect(arrivals(view)).toEqual([PLANNED_ARRIVAL]);
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'stale' });
  });

  it('plans with planned times on 503 and on a timeout', async () => {
    const down = await createAppEngine(0, sources(TOKEN, api([], noOverlay)));
    const view = await down.search(QUERY, { now: T_1400 });
    expect(arrivals(view)).toEqual([PLANNED_ARRIVAL]);
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'unavailable' });

    const never = () => new Promise<Response>(() => undefined);
    const slow = await createAppEngine(0, sources(TOKEN, api([], never), 30));
    const late = await slow.search(QUERY, { now: T_1400 });
    expect(arrivals(late)).toEqual([PLANNED_ARRIVAL]);
    expect(late.realtime).toEqual({ kind: 'planned', reason: 'timeout' });
  });
});

describe('withDeviceToken', () => {
  it('adds the bearer token and keeps other headers; no token means no header', async () => {
    const got: (string | null)[] = [];
    const base: FetchLike = (_url, init) => {
      const h = new Headers(init?.headers);
      got.push(h.get('Authorization'), h.get('X-Other'));
      return Promise.resolve(new Response(''));
    };
    await withDeviceToken(base, 'abc')('/api/x', { headers: { 'X-Other': '1' } });
    await withDeviceToken(base, null)('/api/x');
    expect(got).toEqual(['Bearer abc', '1', null, null]);
  });
});
