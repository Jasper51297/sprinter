/**
 * Heuristic platform-to-platform geometry, used when no station artefact covers a pair
 * (docs/transfer-model.md, "Heuristic fallback").
 */
import type { PathFeatures } from '@sprinter/contracts';
import type { Platform } from '../contracts.ts';
import { HEURISTIC_OTHER, HEURISTIC_RAIL_RAIL, HEURISTIC_SAME_PLATFORM } from './constants.ts';

const EARTH_RADIUS_M = 6371008.8;
const RAD = Math.PI / 180;

/** Great-circle (haversine) distance in metres. */
export function distanceM(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const dLat = (lat2 - lat1) * RAD;
  const dLon = (lon2 - lon1) * RAD;
  const a =
    Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

/** The leading number of a platform code: '5a' → '5', '1-2' → '1'; null when there is none. */
export function baseNumber(code: string | null): string | null {
  const match = code === null ? null : /^\d+/.exec(code);
  return match === null ? null : match[0];
}

/** True when two platform stops are the same physical platform ('5', '5a', '5b'). */
export function samePhysicalPlatform(
  fromIdx: number,
  toIdx: number,
  from: Platform,
  to: Platform,
): boolean {
  const base = baseNumber(from.code);
  return fromIdx === toIdx || (base !== null && base === baseNumber(to.code));
}

/** The heuristic path between two platforms of one complex. */
export function heuristicPath(
  fromIdx: number,
  toIdx: number,
  from: Platform,
  to: Platform,
): PathFeatures {
  const straight = distanceM(from.lat, from.lon, to.lat, to.lon);
  const rule = samePhysicalPlatform(fromIdx, toIdx, from, to)
    ? HEURISTIC_SAME_PLATFORM
    : from.mode === 'rail' && to.mode === 'rail'
      ? HEURISTIC_RAIL_RAIL
      : HEURISTIC_OTHER;
  return {
    horizontal_m: Math.max(rule.minM, rule.factor * straight),
    stairs_up_rise_m: rule.upM,
    stairs_down_rise_m: rule.downM,
    escalators: [],
    lifts: 0,
    safety_flags: [],
    geometry: 'heuristic',
    segments: [],
  };
}
