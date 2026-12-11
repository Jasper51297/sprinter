/**
 * Which engine the worker runs. Today: the FakeEngine (demo data), because the real engine has
 * not landed yet (`ENGINE_IMPLEMENTED` is false in @sprinter/engine, and the package does not
 * yet export factories for the personal transfer model and the risk model).
 *
 * To switch to the real engine once it lands, replace the body of `createAppEngine` with:
 *
 *   const cache = await caches.open(DATA_CACHE_NAME);
 *   const snap = await loadSnapshotFiles(fetch, cache);            // SHA-256 checked
 *   const stations = await loadJsonCached(fetch, cache, DATA_URLS.stations, checkStations);
 *   const delays = await loadJsonCached(fetch, cache, DATA_URLS.delayModel, checkDelayModel);
 *   const snapshot = decodeSnapshot(snap.manifest, snap.files);
 *   const transferModels = <engine's transfer-model factory>(snapshot, stations?.value ?? []);
 *   const risk = <engine's risk-model factory>(delays?.value ?? null);
 *   return createRealAppEngine({ snapshot, engine: createEngine(snapshot, transferModels, risk),
 *                                transferModels, status: <built from the three loads> });
 *
 * Everything above the engine factories already exists and is tested (data/loader.ts,
 * real-engine.ts). The UI does not change.
 */
import type { Epoch } from '@sprinter/engine';
import type { AppEngine } from './api.ts';
import { createFakeEngine } from './fake-engine.ts';

export function createAppEngine(now: Epoch): Promise<AppEngine> {
  return Promise.resolve(createFakeEngine(now));
}
