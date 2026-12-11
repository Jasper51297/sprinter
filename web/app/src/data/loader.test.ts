// @vitest-environment node
import { readFileSync } from 'node:fs';
import { decodeSnapshot } from '@sprinter/engine';
import { describe, expect, it } from 'vitest';
import {
  checkDelayModel,
  checkManifest,
  checkStations,
  DATA_URLS,
  DataIntegrityError,
  loadJsonCached,
  loadSnapshotFiles,
  type CacheLike,
  type FetchLike,
} from './loader.ts';

// The cross-language contract sample written by Python (make codegen).
const SAMPLE = new URL('../../../../data/fixtures/snapshots/contract-sample/', import.meta.url);
const manifestText = readFileSync(new URL('manifest.json', SAMPLE), 'utf8');
const manifest = checkManifest(JSON.parse(manifestText));
const fileBytes = new Map(
  manifest.files.map((f) => [
    DATA_URLS.snapshotFile(manifest.snapshot_id, f.file),
    new Uint8Array(readFileSync(new URL(f.file, SAMPLE))),
  ]),
);

function memoryCache(): CacheLike & { keys: () => string[] } {
  const map = new Map<string, Response>();
  return {
    match: (url) => Promise.resolve(map.get(url)?.clone()),
    put: (url, res) => {
      map.set(url, res);
      return Promise.resolve();
    },
    keys: () => [...map.keys()],
  };
}

function server(overrides: Map<string, Uint8Array> = new Map()): FetchLike & { calls: string[] } {
  const calls: string[] = [];
  const fn = (url: string): Promise<Response> => {
    calls.push(url);
    if (url === DATA_URLS.snapshotManifest) {
      return Promise.resolve(new Response(manifestText));
    }
    const bytes = overrides.get(url) ?? fileBytes.get(url);
    return Promise.resolve(bytes ? new Response(bytes.slice()) : new Response('', { status: 404 }));
  };
  return Object.assign(fn, { calls });
}

const offline: FetchLike = () => Promise.reject(new TypeError('offline'));

describe('loadSnapshotFiles', () => {
  it('downloads, verifies SHA-256, caches, and decodes the contract sample', async () => {
    const cache = memoryCache();
    const loaded = await loadSnapshotFiles(server(), cache);
    expect(loaded?.source).toBe('network');
    const snapshot = decodeSnapshot(loaded!.manifest, loaded!.files);
    expect(snapshot.complexes.length).toBe(3);
    expect(cache.keys()).toContain(DATA_URLS.snapshotManifest);
  });

  it('works offline from the cache', async () => {
    const cache = memoryCache();
    await loadSnapshotFiles(server(), cache);
    const again = await loadSnapshotFiles(offline, cache);
    expect(again?.source).toBe('cache');
    expect(Object.keys(again!.files)).toHaveLength(manifest.files.length);
  });

  it('reuses cached files whose hash still matches', async () => {
    const cache = memoryCache();
    await loadSnapshotFiles(server(), cache);
    const fetchAgain = server();
    await loadSnapshotFiles(fetchAgain, cache);
    expect(fetchAgain.calls).toEqual([DATA_URLS.snapshotManifest]);
  });

  it('rejects a file whose bytes do not match the manifest', async () => {
    const first = manifest.files[0]!;
    const tampered = new Map([
      [DATA_URLS.snapshotFile(manifest.snapshot_id, first.file), new Uint8Array([1, 2, 3])],
    ]);
    const cache = memoryCache();
    await expect(loadSnapshotFiles(server(tampered), cache)).rejects.toThrow(DataIntegrityError);
    expect(cache.keys()).not.toContain(DATA_URLS.snapshotManifest);
  });

  it('returns null with neither network nor cache', async () => {
    expect(await loadSnapshotFiles(offline, memoryCache())).toBeNull();
  });

  it('refuses manifests with unsafe file names', () => {
    const evil = JSON.parse(manifestText);
    evil.files[0].file = '../../etc/passwd';
    expect(() => checkManifest(evil)).toThrow(DataIntegrityError);
  });
});

describe('loadJsonCached', () => {
  it('prefers the network, falls back to the cache, validates both', async () => {
    const cache = memoryCache();
    const model = { format_version: 1, built_at: 5, entries: [], bin_edges_s: [0, 1] };
    const online: FetchLike = () => Promise.resolve(new Response(JSON.stringify(model)));
    expect(await loadJsonCached(online, cache, DATA_URLS.delayModel, checkDelayModel)).toEqual({
      value: model,
      source: 'network',
    });
    expect(await loadJsonCached(offline, cache, DATA_URLS.delayModel, checkDelayModel)).toEqual({
      value: model,
      source: 'cache',
    });
    expect(
      await loadJsonCached(offline, memoryCache(), DATA_URLS.stations, checkStations),
    ).toBeNull();
    expect(() => checkStations([{ format_version: 2 }])).toThrow(DataIntegrityError);
  });
});
