/**
 * Sprinter routing engine: public entry point.
 *
 * This package must stay pure: no network, no filesystem, no clock, no hidden randomness.
 * Its tsconfig has no Node or DOM types, and eslint forbids `fetch`, `Date` and `Math.random`.
 *
 *   const models = createTransferModels(snapshot, stationArtefacts, calibration);
 *   const risk = createRiskModel(snapshot, delayModel, calibration);
 *   const engine = createEngine(snapshot, models, risk); // calibration lives in the models
 *   engine.search(query, overlay);
 */
export type * from './contracts.ts';
export { DEFAULT_PROFILES, PROFILE_ORDER } from './profiles.ts';
export { decodeSnapshot, SnapshotFormatError } from './snapshot/decode.ts';
export { createEngine, ENGINE_IMPLEMENTED } from './engine.ts';
export { createTransferModels, type SprinterTransferModels } from './transfer/index.ts';
export { createRiskModel } from './risk/index.ts';
export { formatLocalTime, timeBucket, type TimeBucket } from './time/amsterdam.ts';
// The placeholder engine stays available for tests that want "no engine at all".
export { createStubEngine, stubRiskModel, stubTransferModels } from './stub.ts';

/** Bumped whenever the public contracts change incompatibly. */
export const ENGINE_API_VERSION = 1;
