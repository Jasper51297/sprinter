// @vitest-environment node
import { readFileSync } from 'node:fs';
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
function api(seen: string[] = []): FetchLike {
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
    return Promise.resolve(new Response('', { status: 503 })); // no delay model yet
  };
}

function sources(token: string | null, fetchFn: FetchLike = api()): DataSources {
  const cache = memoryCache();
  return {
    fetch: fetchFn,
    openCache: () => Promise.resolve(cache),
    deviceToken: () => Promise.resolve(token),
  };
}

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
