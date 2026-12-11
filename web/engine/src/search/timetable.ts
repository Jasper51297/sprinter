/**
 * The timetable as the search sees it: effective (realtime) stop events plus index structures.
 *
 * RAPTOR scans *patterns*: trips with the same mode and the same sequence of platforms, sorted
 * by time. Within one pattern no trip may overtake another (otherwise "the earliest trip you can
 * board" would not be the earliest to arrive), so a group whose trips overtake is split into
 * several patterns. Everything is stored in flat typed arrays (fast and compact on a phone).
 */
import type { RealtimeOverlay } from '@sprinter/contracts';
import type { TimetableSnapshot } from '../contracts.ts';
import { applyOverlay, plannedEvents, type EffectiveEvents } from '../realtime/overlay.ts';

export interface Timetable extends EffectiveEvents {
  readonly snapshot: TimetableSnapshot;
  readonly overlay: RealtimeOverlay | null;
  readonly tripFirst: Int32Array;
  readonly tripMode: readonly string[];
  readonly platformComplex: Int32Array;
  /** Platforms of complex c: complexPlats[complexPlatStart[c] .. complexPlatStart[c + 1]). */
  readonly complexPlatStart: Int32Array;
  readonly complexPlats: Int32Array;
  readonly patternCount: number;
  /** Platforms of pattern p: patStops[patStopStart[p] .. patStopStart[p + 1]). */
  readonly patStopStart: Int32Array;
  readonly patStops: Int32Array;
  /** Trips of pattern p, sorted by time: patTrips[patTripStart[p] .. patTripStart[p + 1]). */
  readonly patTripStart: Int32Array;
  readonly patTrips: Int32Array;
  /** (pattern, position) pairs at platform q: platPat*[platPatStart[q] .. platPatStart[q + 1]). */
  readonly platPatStart: Int32Array;
  readonly platPatPattern: Int32Array;
  readonly platPatPos: Int32Array;
}

/** Flatten lists of numbers into (start offsets, values). */
function flatten(lists: readonly (readonly number[])[]): [Int32Array, Int32Array] {
  const start = new Int32Array(lists.length + 1);
  lists.forEach((list, i) => {
    start[i + 1] = (start[i] as number) + list.length;
  });
  return [start, Int32Array.from(lists.flat())];
}

/** True when trip b never runs ahead of trip a at any stop (same pattern, same length). */
function notBefore(ev: EffectiveEvents, firstA: number, firstB: number, length: number): boolean {
  for (let i = 0; i < length; i++) {
    if (
      (ev.departure[firstB + i] as number) < (ev.departure[firstA + i] as number) ||
      (ev.arrival[firstB + i] as number) < (ev.arrival[firstA + i] as number)
    ) {
      return false;
    }
  }
  return true;
}

export function buildTimetable(
  snapshot: TimetableSnapshot,
  tripIndex: ReadonlyMap<string, number>,
  overlay?: RealtimeOverlay,
): Timetable {
  const ev =
    overlay === undefined ? plannedEvents(snapshot) : applyOverlay(snapshot, overlay, tripIndex);
  const tripFirst = Int32Array.from(snapshot.trips, (t) => t.firstEvent);
  const tripMode = snapshot.trips.map(
    (t) => (snapshot.routes[t.routeIdx] as { mode: string }).mode,
  );
  const platformComplex = Int32Array.from(snapshot.platforms, (p) => p.complexIdx);
  const byComplex: number[][] = snapshot.complexes.map(() => []);
  snapshot.platforms.forEach((p, i) => {
    (byComplex[p.complexIdx] as number[]).push(i);
  });
  const [complexPlatStart, complexPlats] = flatten(byComplex);

  // Group trips by mode + platform sequence (insertion order keeps this deterministic).
  const groups = new Map<string, number[]>();
  snapshot.trips.forEach((trip, t) => {
    if (ev.tripCancelled[t] === 1) {
      return;
    }
    const stops = Array.from(
      ev.platformIdx.subarray(trip.firstEvent, trip.firstEvent + trip.eventCount),
    );
    const key = `${tripMode[t] as string}|${stops.join(',')}`;
    const group = groups.get(key);
    if (group === undefined) {
      groups.set(key, [t]);
    } else {
      group.push(t);
    }
  });

  const patternStops: number[][] = [];
  const patternTrips: number[][] = [];
  for (const trips of groups.values()) {
    const first = trips[0] as number;
    const length = (snapshot.trips[first] as { eventCount: number }).eventCount;
    const stops = Array.from(
      ev.platformIdx.subarray(tripFirst[first], (tripFirst[first] as number) + length),
    );
    const byTime = [...trips].sort(
      (a, b) =>
        (ev.departure[tripFirst[a] as number] as number) -
          (ev.departure[tripFirst[b] as number] as number) ||
        (ev.arrival[(tripFirst[a] as number) + length - 1] as number) -
          (ev.arrival[(tripFirst[b] as number) + length - 1] as number) ||
        a - b,
    );
    const split: number[][] = [];
    for (const t of byTime) {
      const fits = split.find((s) =>
        notBefore(
          ev,
          tripFirst[s[s.length - 1] as number] as number,
          tripFirst[t] as number,
          length,
        ),
      );
      if (fits === undefined) {
        split.push([t]);
      } else {
        fits.push(t);
      }
    }
    for (const s of split) {
      patternStops.push(stops);
      patternTrips.push(s);
    }
  }

  const atPlatform: [number, number][][] = snapshot.platforms.map(() => []);
  patternStops.forEach((stops, p) => {
    stops.forEach((platform, pos) => {
      (atPlatform[platform] as [number, number][]).push([p, pos]);
    });
  });
  const [patStopStart, patStops] = flatten(patternStops);
  const [patTripStart, patTrips] = flatten(patternTrips);
  const [platPatStart, platPatPattern] = flatten(atPlatform.map((l) => l.map(([p]) => p)));
  const platPatPos = Int32Array.from(atPlatform.flatMap((l) => l.map(([, pos]) => pos)));

  return {
    ...ev,
    snapshot,
    overlay: overlay ?? null,
    tripFirst,
    tripMode,
    platformComplex,
    complexPlatStart,
    complexPlats,
    patternCount: patternStops.length,
    patStopStart,
    patStops,
    patTripStart,
    patTrips,
    platPatStart,
    platPatPattern,
    platPatPos,
  };
}
