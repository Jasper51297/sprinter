/**
 * Which engine the worker runs.
 *
 * - The real engine, on the timetable snapshot, station maps and delay model from the server
 *   (or from the offline cache when there is no network).
 * - The FakeEngine (demo data, clearly bannered in the app) only when no timetable has ever been
 *   downloaded: no device token yet, or never online.
 *
 * Every /api request carries the device token from Settings (stored on this phone only). The
 * snapshot is SHA-256 checked before it is decoded; a corrupt download is an error, never
 * silently replaced by demo data.
 *
 * The real engine also gets an overlay client (data/overlay.ts): each search fetches or reuses
 * the realtime overlay for the loaded snapshot, in memory only. The demo engine has none.
 */
import type { DelayModel, StationArtefact } from '@sprinter/contracts';
import {
  createEngine,
  createRiskModel,
  createTransferModels,
  decodeSnapshot,
  type Epoch,
  type Mode,
  type Seconds,
} from '@sprinter/engine';
import {
  checkDelayModel,
  checkStations,
  DATA_CACHE_NAME,
  DATA_URLS,
  loadJsonCached,
  loadSnapshotFiles,
  type CacheLike,
  type FetchLike,
  type LoadedJson,
  type LoadedSnapshot,
} from '../data/loader.ts';
import { createOverlayClient } from '../data/overlay.ts';
import { openStore } from '../storage/db.ts';
import type { AppEngine, DataStatus } from './api.ts';
import { createFakeEngine } from './fake-engine.ts';
import { createRealAppEngine } from './real-engine.ts';

/** Where the worker gets its data; injectable so tests need no browser. */
export interface DataSources {
  readonly fetch: FetchLike;
  openCache(): Promise<CacheLike>;
  deviceToken(): Promise<string | null>;
  /** How long a search waits for the realtime overlay (default 3 s); tests shorten it. */
  readonly overlayTimeoutMs?: number;
}

/** Adds `Authorization: Bearer <token>` to every request (no header without a token). */
export function withDeviceToken(fetchFn: FetchLike, token: string | null): FetchLike {
  if (token === null) {
    return fetchFn;
  }
  return (url, init) => {
    const headers = new Headers(init?.headers);
    headers.set('Authorization', `Bearer ${token}`);
    return fetchFn(url, { ...init, headers });
  };
}

export function dataStatus(
  snap: LoadedSnapshot,
  stations: LoadedJson<StationArtefact[]> | null,
  delays: LoadedJson<DelayModel> | null,
): DataStatus {
  const doorCloseLeadS: Partial<Record<Mode, Seconds>> = {};
  for (const m of snap.manifest.modes.modes) {
    if (m.enabled) {
      doorCloseLeadS[m.mode] = m.door_close_lead_s;
    }
  }
  const hasMaps = stations !== null && stations.value.length > 0;
  return {
    demo: false,
    snapshotId: snap.manifest.snapshot_id,
    timetable: {
      source: snap.source,
      builtAt: snap.manifest.created_at,
      validFrom: snap.manifest.valid_from,
      validTo: snap.manifest.valid_to,
      serviceDates: snap.manifest.service_dates,
    },
    stations: { source: stations?.source ?? 'missing', builtAt: null },
    delays: { source: delays?.source ?? 'missing', builtAt: delays?.value.built_at ?? null },
    doorCloseLeadS,
    attribution: [
      ...snap.manifest.attribution,
      ...(delays === null ? [] : [delays.value.source]),
      ...(hasMaps ? ['Station maps: © OpenStreetMap contributors, ODbL.'] : []),
    ],
  };
}

export async function createAppEngine(
  now: Epoch,
  sources: DataSources = browserSources(),
): Promise<AppEngine> {
  const cache = await sources.openCache();
  const token = await sources.deviceToken();
  const fetchFn = withDeviceToken(sources.fetch, token);
  const snap = await loadSnapshotFiles(fetchFn, cache);
  if (snap === null) {
    return createFakeEngine(now);
  }
  const [stations, delays] = await Promise.all([
    loadJsonCached(fetchFn, cache, DATA_URLS.stations, checkStations),
    loadJsonCached(fetchFn, cache, DATA_URLS.delayModel, checkDelayModel),
  ]);
  const snapshot = decodeSnapshot(snap.manifest, snap.files);
  const stationMap = new Map((stations?.value ?? []).map((s) => [s.complex_id, s] as const));
  const transferModels = createTransferModels(snapshot, stationMap);
  const risk = createRiskModel(snapshot, delays?.value);
  return createRealAppEngine({
    snapshot,
    engine: createEngine(snapshot, transferModels, risk),
    transferModels,
    status: dataStatus(snap, stations, delays),
    overlays: createOverlayClient({
      fetch: fetchFn,
      hasToken: token !== null,
      snapshotId: snap.manifest.snapshot_id,
      ...(sources.overlayTimeoutMs === undefined ? {} : { timeoutMs: sources.overlayTimeoutMs }),
    }),
  });
}

function browserSources(): DataSources {
  return {
    fetch: (url, init) => fetch(url, init),
    openCache: () => caches.open(DATA_CACHE_NAME),
    deviceToken: async () => {
      const value = await (await openStore()).get('deviceToken');
      return typeof value === 'string' && value !== '' ? value : null;
    },
  };
}
