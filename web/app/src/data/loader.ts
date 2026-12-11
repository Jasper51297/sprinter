/**
 * Offline-first data: the timetable snapshot, station artefacts and the delay model.
 *
 * Runs inside the engine worker. Each dataset is fetched from the same origin and kept in Cache
 * Storage, so search keeps working without a network. When the network is unreachable the
 * cached copy is used, and its age is shown in the app.
 *
 * Snapshot files are checked against the SHA-256 in the manifest before they are decoded or
 * cached (docs/snapshot-format.md). Cached files are keyed by their hash, so a half-finished
 * update can never mix files from two snapshots.
 *
 * The URLs are the server's API routes (server/src/sprinter_api/app.py). Every /api request
 * carries the device token (see engine/select-engine.ts). Snapshot files are addressed by
 * snapshot id, so files of two different snapshots can never be mixed in the cache.
 */
import type { DelayModel, SnapshotManifest, StationArtefact } from '@sprinter/contracts';

export const DATA_CACHE_NAME = 'sprinter-data-v1';

export const DATA_URLS = {
  snapshotManifest: '/api/snapshot/manifest',
  snapshotFile: (snapshotId: string, file: string): string =>
    `/api/snapshot/${encodeURIComponent(snapshotId)}/${file}`,
  stations: '/api/stations',
  delayModel: '/api/delay-model',
  /** The whole realtime overlay: no parameters, so it says nothing about your journey. */
  overlay: '/api/overlay',
} as const;

/** The subset of the Cache Storage API used here (a real `Cache` satisfies it). */
export interface CacheLike {
  match(url: string): Promise<Response | undefined>;
  put(url: string, response: Response): Promise<void>;
}

export type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export class DataIntegrityError extends Error {
  override name = 'DataIntegrityError';
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes as Uint8Array<ArrayBuffer>);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const SAFE_FILE = /^[a-z0-9_-]{1,64}\.arrow$/;
const SAFE_SNAPSHOT_ID = /^[A-Za-z0-9._-]{1,96}$/;
const SHA256 = /^[0-9a-f]{64}$/;

/** Checks the parts of the manifest this loader relies on; decodeSnapshot checks the rest. */
export function checkManifest(value: unknown): SnapshotManifest {
  if (!isObj(value) || value['format_version'] !== 1 || !Array.isArray(value['files'])) {
    throw new DataIntegrityError('snapshot manifest: not a format-1 manifest');
  }
  if (typeof value['snapshot_id'] !== 'string' || !SAFE_SNAPSHOT_ID.test(value['snapshot_id'])) {
    throw new DataIntegrityError('snapshot manifest: missing or unsafe snapshot_id');
  }
  for (const f of value['files'] as unknown[]) {
    if (
      !isObj(f) ||
      typeof f['file'] !== 'string' ||
      !SAFE_FILE.test(f['file']) ||
      typeof f['sha256'] !== 'string' ||
      !SHA256.test(f['sha256'])
    ) {
      throw new DataIntegrityError('snapshot manifest: bad file entry');
    }
  }
  if (typeof value['snapshot_id'] !== 'string' || typeof value['created_at'] !== 'number') {
    throw new DataIntegrityError('snapshot manifest: missing id or creation time');
  }
  return value as unknown as SnapshotManifest;
}

export interface LoadedSnapshot {
  readonly manifest: SnapshotManifest;
  readonly files: Readonly<Record<string, Uint8Array>>;
  readonly source: 'network' | 'cache';
}

async function tryFetch(fetchFn: FetchLike, url: string): Promise<Response | null> {
  try {
    const res = await fetchFn(url, { cache: 'no-cache', credentials: 'same-origin' });
    return res.ok ? res : null;
  } catch {
    return null; // offline or unreachable: the cached copy will do
  }
}

const jsonResponse = (value: unknown): Response =>
  new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });

/**
 * The newest snapshot available: from the network when reachable, else from the cache.
 * Returns null when there is neither. Throws DataIntegrityError on a hash mismatch.
 */
export async function loadSnapshotFiles(
  fetchFn: FetchLike,
  cache: CacheLike,
): Promise<LoadedSnapshot | null> {
  const fromNetwork = await tryFetch(fetchFn, DATA_URLS.snapshotManifest);
  const source: 'network' | 'cache' = fromNetwork === null ? 'cache' : 'network';
  const manifestResponse = fromNetwork ?? (await cache.match(DATA_URLS.snapshotManifest));
  const manifest: SnapshotManifest | null =
    manifestResponse === undefined ? null : checkManifest(await manifestResponse.json());
  if (manifest === null) {
    return null;
  }
  const files: Record<string, Uint8Array> = {};
  for (const entry of manifest.files) {
    const url = DATA_URLS.snapshotFile(manifest.snapshot_id, entry.file);
    const cached = await cache.match(url);
    let bytes = cached === undefined ? null : new Uint8Array(await cached.arrayBuffer());
    if (bytes === null || (await sha256Hex(bytes)) !== entry.sha256) {
      if (source === 'cache') {
        throw new DataIntegrityError(`cached snapshot file ${entry.file} is missing or corrupt`);
      }
      const res = await tryFetch(fetchFn, url);
      if (res === null) {
        throw new DataIntegrityError(`could not download ${entry.file}`);
      }
      bytes = new Uint8Array(await res.arrayBuffer());
      if ((await sha256Hex(bytes)) !== entry.sha256) {
        throw new DataIntegrityError(`${entry.file}: SHA-256 does not match the manifest`);
      }
      await cache.put(url, new Response(bytes.slice()));
    }
    files[entry.file] = bytes;
  }
  if (source === 'network') {
    // Written last: the cached manifest only ever points at files that are fully cached.
    await cache.put(DATA_URLS.snapshotManifest, jsonResponse(manifest));
  }
  return { manifest, files, source };
}

export interface LoadedJson<T> {
  readonly value: T;
  readonly source: 'network' | 'cache';
}

/** Network first, cache as fallback; the value is validated before it is used or cached. */
export async function loadJsonCached<T>(
  fetchFn: FetchLike,
  cache: CacheLike,
  url: string,
  check: (value: unknown) => T,
): Promise<LoadedJson<T> | null> {
  const res = await tryFetch(fetchFn, url);
  if (res !== null) {
    const value = check(await res.json());
    await cache.put(url, jsonResponse(value));
    return { value, source: 'network' };
  }
  const cached = await cache.match(url);
  return cached === undefined ? null : { value: check(await cached.json()), source: 'cache' };
}

export function checkStations(value: unknown): StationArtefact[] {
  if (!Array.isArray(value) || !value.every((s) => isObj(s) && s['format_version'] === 1)) {
    throw new DataIntegrityError('station artefacts: expected a list of format-1 artefacts');
  }
  return value as StationArtefact[];
}

export function checkDelayModel(value: unknown): DelayModel {
  if (
    !isObj(value) ||
    value['format_version'] !== 1 ||
    typeof value['built_at'] !== 'number' ||
    !Array.isArray(value['entries'])
  ) {
    throw new DataIntegrityError('delay model: not a format-1 delay model');
  }
  return value as unknown as DelayModel;
}
