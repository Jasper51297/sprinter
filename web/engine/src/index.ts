/**
 * Sprinter routing engine: public entry point.
 *
 * This package must stay pure: no network, no filesystem, no clock, no hidden randomness.
 * Its tsconfig has no Node or DOM types, and eslint forbids `fetch`, `Date` and `Math.random`.
 */
export type * from './contracts.ts';
export { DEFAULT_PROFILES, PROFILE_ORDER } from './profiles.ts';
export { decodeSnapshot, SnapshotFormatError } from './snapshot/decode.ts';

/** Bumped whenever the public contracts change incompatibly. */
export const ENGINE_API_VERSION = 1;
