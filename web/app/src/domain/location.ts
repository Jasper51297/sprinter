/**
 * "Use my location": the nearest station to where the phone is, worked out on the phone
 * (decision D26). The position is asked of the browser once, used here and then forgotten; it
 * is never stored and never sent anywhere. Only the chosen station's id ever reaches the server,
 * as part of a search. Stations without a position, and those the server flags
 * (`nearestExcluded`: stations abroad, RET "Onbekend" stop areas), are never picked.
 *
 * This is the only module that uses `navigator.geolocation` (lint enforces it).
 */
import type { StationOption } from '@sprinter/contracts';
import { formatFixed, t } from '../i18n/index.ts';

/** A position in degrees (WGS84). */
export interface Position {
  readonly lat: number;
  readonly lon: number;
}

/** Why there is no position: refused by the person or the browser, not found, or no support. */
export type LocationProblem = 'denied' | 'unavailable' | 'unsupported';

export class LocationFailure extends Error {
  readonly problem: LocationProblem;

  constructor(problem: LocationProblem) {
    super(problem);
    this.name = 'LocationFailure';
    this.problem = problem;
  }
}

const EARTH_RADIUS_M = 6_371_008.8;
const rad = (deg: number): number => (deg * Math.PI) / 180;

/** The distance in metres between two positions along the earth's surface (haversine). */
export function distanceM(a: Position, b: Position): number {
  const dLat = rad(b.lat - a.lat);
  const dLon = rad(b.lon - a.lon);
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** The nearest station that may be picked, with its distance; null when none has a position. */
export function nearestStation(
  stations: readonly StationOption[],
  here: Position,
): { readonly station: StationOption; readonly distanceM: number } | null {
  let best: { station: StationOption; distanceM: number } | null = null;
  for (const station of stations) {
    if (station.nearestExcluded || station.lat === null || station.lon === null) {
      continue;
    }
    const d = distanceM(here, { lat: station.lat, lon: station.lon });
    if (best === null || d < best.distanceM) {
      best = { station, distanceM: d };
    }
  }
  return best;
}

/** '350 m' (to 10 m) under a kilometre, else '2,4 km' / '2.4 km' (one decimal). */
export function formatDistance(metres: number): string {
  if (metres < 1000) {
    return t('search.distance.m', { n: Math.max(10, Math.round(metres / 10) * 10) });
  }
  return t('search.distance.km', { km: formatFixed(metres / 1000, 1) });
}

/** How long the browser may take to find the position. */
export const LOCATE_TIMEOUT_MS = 15_000;

/** Whether this browser can give a position at all. */
export function canLocate(): boolean {
  return typeof navigator !== 'undefined' && 'geolocation' in navigator;
}

/**
 * The phone's position, asked once (the browser asks the person first). Throws
 * `LocationFailure`. A position up to a minute old will do.
 */
export function locate(): Promise<Position> {
  if (!canLocate()) {
    return Promise.reject(new LocationFailure('unsupported'));
  }
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude }),
      (e) => reject(new LocationFailure(e.code === e.PERMISSION_DENIED ? 'denied' : 'unavailable')),
      { enableHighAccuracy: false, maximumAge: 60_000, timeout: LOCATE_TIMEOUT_MS },
    );
  });
}
