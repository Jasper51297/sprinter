/**
 * Test helper: an exhaustive reference for the search, by plain recursion over stop events (no
 * RAPTOR, no labels, no patterns). Used by the property tests to check pass 1 exactly and
 * pass 2's earliest arrivals.
 */
import type { TimetableSnapshot } from '../contracts.ts';
import type { EffectiveEvents } from '../realtime/overlay.ts';

export type Front = readonly (readonly [dep: number, arr: number, rides: number])[];

/**
 * The reference: every official-rule journey, by plain recursion over stop events. A journey
 * boards at the origin inside the window, rides, and changes only where the conservative model
 * allows (needed ≤ departure − arrival, boarding and alighting permitted, never to the same
 * trip); it never gets off at the origin again, and ends when it gets off at the destination.
 * Returns the Pareto front over (leave later, arrive earlier, fewer rides).
 */
export function referenceFront(
  snap: TimetableSnapshot,
  ev: EffectiveEvents,
  needed: (from: number, to: number, inTrip: number, outTrip: number, at: number) => number | null,
  origin: number,
  destination: number,
  windowStart: number,
  windowEnd: number,
  maxRides: number,
): Front {
  const tripOf = snap.events.tripIdx;
  const complexOf = (e: number) =>
    (snap.platforms[ev.platformIdx[e] as number] as { complexIdx: number }).complexIdx;
  const lastOf = (e: number) => {
    const t = snap.trips[tripOf[e] as number] as { firstEvent: number; eventCount: number };
    return t.firstEvent + t.eventCount - 1;
  };
  const boardable: number[][] = snap.complexes.map(() => []);
  for (let e = 0; e < snap.events.length; e++) {
    if (ev.pickup[e] === 0 && e < lastOf(e)) (boardable[complexOf(e)] as number[]).push(e);
  }
  const memo = new Map<number, number>();
  /** Earliest arrival riding from boarding event b, with `rides` rides including this one. */
  const ride = (b: number, rides: number): number => {
    let best = Infinity;
    for (let a = b + 1; a <= lastOf(b); a++) {
      if (ev.dropOff[a] !== 0) continue;
      const c = complexOf(a);
      if (c === destination) best = Math.min(best, ev.arrival[a] as number);
      else if (c !== origin && rides > 1) best = Math.min(best, change(a, rides - 1));
    }
    return best;
  };
  /** Earliest arrival after getting off at event a, with at most `rides` more rides. */
  const change = (a: number, rides: number): number => {
    const key = a * (maxRides + 1) + rides;
    const cached = memo.get(key);
    if (cached !== undefined) return cached;
    let best = Infinity;
    for (const b of boardable[complexOf(a)] as number[]) {
      if (tripOf[b] === tripOf[a]) continue;
      const n = needed(
        ev.platformIdx[a] as number,
        ev.platformIdx[b] as number,
        tripOf[a] as number,
        tripOf[b] as number,
        ev.arrival[a] as number,
      );
      if (n === null || !((ev.departure[b] as number) - (ev.arrival[a] as number) >= n)) continue;
      best = Math.min(best, ride(b, rides));
    }
    memo.set(key, best);
    return best;
  };
  const points: [number, number, number][] = [];
  for (const b of boardable[origin] as number[]) {
    const dep = ev.departure[b] as number;
    if (dep < windowStart || dep > windowEnd) continue;
    for (let r = 1; r <= maxRides; r++) {
      const arr = ride(b, r);
      if (arr < Infinity) points.push([dep, arr, r]);
    }
  }
  return paretoFront(points);
}

export function paretoFront(points: Front): Front {
  const unique = [...new Map(points.map((p) => [p.join(','), p])).values()];
  return unique
    .filter((p) => !unique.some((q) => q !== p && q[0] >= p[0] && q[1] <= p[1] && q[2] <= p[2]))
    .sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
}
