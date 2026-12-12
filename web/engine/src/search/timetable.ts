/**
 * The timetable as the search sees it: effective (realtime) stop events plus index structures.
 *
 * RAPTOR scans *patterns*: trips with the same mode, the same sequence of platforms and the same
 * boarding/alighting availability at every stop (after realtime: a skipped stop or a set-down-
 * only stop makes a different pattern), sorted by time. Within one pattern no trip may overtake
 * another, so a group whose trips overtake is split into several patterns. Together this makes
 * "the first trip you can catch" the best one on the pattern: it is no later anywhere further
 * along, and it lets you off wherever any later one does. Everything is stored in flat typed arrays (fast and compact on a phone).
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
  /**
   * Per trip: the earliest and the latest departure of its stop events. Both only grow along a
   * pattern (no overtaking), so a search can binary-search the trips of its time range and its
   * cost does not grow with the days the snapshot holds beyond the query.
   */
  readonly tripMinDep: Float64Array;
  readonly tripMaxDep: Float64Array;
  /** Per pattern: its earliest departure. Patterns are numbered in this order. */
  readonly patStart: Float64Array;
  /** (pattern, position) pairs at platform q: platPat*[platPatStart[q] .. platPatStart[q + 1]). */
  readonly platPatStart: Int32Array;
  readonly platPatPattern: Int32Array;
  readonly platPatPos: Int32Array;
  /** Small integer per mode of each trip (labels of different modes are not comparable). */
  readonly tripModeIdx: Uint8Array;
  /**
   * Official rules that name the inbound trip, per stop event: RULE_FAV when the trip has a
   * rule from this platform that can make a change easier than the general rules (type 0/1/2),
   * RULE_UNFAV when one can make it harder (type 2/3). An earlier arrival on another trip is
   * then not automatically better (see raptor.ts).
   */
  readonly eventRuleFlags: Uint8Array;
  /** Per trip: the last stop position with a RULE_FAV / RULE_UNFAV rule, or -1. */
  readonly favUntil: Int32Array;
  readonly unfavUntil: Int32Array;
  /**
   * Per stop event (trip t at position pos): the index in patTrips of the first trip at or
   * after t in its pattern that has a RULE_FAV rule after pos; the pattern's end when none.
   */
  readonly nextFav: Int32Array;
}

export const RULE_FAV = 1;
export const RULE_UNFAV = 2;

/** Rule flags per (platform, inbound trip), from rules that name the inbound trip. */
function inboundRuleFlags(snapshot: TimetableSnapshot): Map<number, number> {
  const flags = new Map<number, number>();
  const trips = snapshot.trips.length;
  for (const r of snapshot.changeRules) {
    if (r.fromTripIdx === null) {
      continue;
    }
    const bits =
      r.transferType === 3 ? RULE_UNFAV : r.transferType === 2 ? RULE_FAV | RULE_UNFAV : RULE_FAV;
    const key = r.fromPlatformIdx * trips + r.fromTripIdx;
    flags.set(key, (flags.get(key) ?? 0) | bits);
  }
  return flags;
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
    // Boarding and alighting types per stop (GTFS 0-3 each), one character per stop.
    let access = '';
    for (let e = trip.firstEvent; e < trip.firstEvent + trip.eventCount; e++) {
      access += String.fromCharCode(65 + (ev.pickup[e] as number) + 4 * (ev.dropOff[e] as number));
    }
    const key = `${tripMode[t] as string}|${stops.join(',')}|${access}`;
    const group = groups.get(key);
    if (group === undefined) {
      groups.set(key, [t]);
    } else {
      group.push(t);
    }
  });

  const tripMinDep = new Float64Array(snapshot.trips.length).fill(Infinity);
  const tripMaxDep = new Float64Array(snapshot.trips.length).fill(-Infinity);
  snapshot.trips.forEach((trip, t) => {
    for (let e = trip.firstEvent; e < trip.firstEvent + trip.eventCount; e++) {
      const dep = ev.departure[e] as number;
      tripMinDep[t] = Math.min(tripMinDep[t] as number, dep);
      tripMaxDep[t] = Math.max(tripMaxDep[t] as number, dep);
    }
  });
  const rawStops: number[][] = [];
  const rawTrips: number[][] = [];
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
      rawStops.push(stops);
      rawTrips.push(s);
    }
  }
  // Number the patterns by their earliest departure, so every platform's list of patterns is in
  // time order: a search stops at the first one that starts after its horizon, and patterns of
  // later days cost it nothing.
  const startOf = (trips: readonly number[]): number =>
    Math.min(...trips.map((t) => tripMinDep[t] as number));
  const starts = rawTrips.map(startOf);
  const order = rawTrips.map((_, p) => p);
  order.sort((a, b) => (starts[a] as number) - (starts[b] as number) || a - b);
  const patternStops = order.map((p) => rawStops[p] as number[]);
  const patternTrips = order.map((p) => rawTrips[p] as number[]);
  const patStart = Float64Array.from(order, (p) => starts[p] as number);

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

  // Trip-specific official rules, on the effective (realtime) platforms.
  const ruleFlags = inboundRuleFlags(snapshot);
  const eventRuleFlags = new Uint8Array(ev.platformIdx.length);
  const favUntil = new Int32Array(snapshot.trips.length).fill(-1);
  const unfavUntil = new Int32Array(snapshot.trips.length).fill(-1);
  if (ruleFlags.size > 0) {
    snapshot.trips.forEach((trip, t) => {
      for (let pos = 0; pos < trip.eventCount; pos++) {
        const e = trip.firstEvent + pos;
        const f = ruleFlags.get((ev.platformIdx[e] as number) * snapshot.trips.length + t) ?? 0;
        eventRuleFlags[e] = f;
        if ((f & RULE_FAV) !== 0) favUntil[t] = pos;
        if ((f & RULE_UNFAV) !== 0) unfavUntil[t] = pos;
      }
    });
  }
  const nextFav = new Int32Array(ev.platformIdx.length);
  patternTrips.forEach((trips, p) => {
    const end = patTripStart[p + 1] as number;
    const length = (patternStops[p] as number[]).length;
    for (let pos = 0; pos < length; pos++) {
      let next = end;
      for (let i = trips.length - 1; i >= 0; i--) {
        const t = trips[i] as number;
        if ((favUntil[t] as number) > pos) {
          next = (patTripStart[p] as number) + i;
        }
        nextFav[(tripFirst[t] as number) + pos] = next;
      }
    }
  });
  const modeIds = new Map<string, number>();
  const tripModeIdx = Uint8Array.from(tripMode, (m) => {
    if (!modeIds.has(m)) modeIds.set(m, modeIds.size);
    return modeIds.get(m) as number;
  });

  return {
    ...ev,
    snapshot,
    overlay: overlay ?? null,
    tripModeIdx,
    eventRuleFlags,
    favUntil,
    unfavUntil,
    nextFav,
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
    tripMinDep,
    tripMaxDep,
    patStart,
    platPatStart,
    platPatPattern,
    platPatPos,
  };
}
