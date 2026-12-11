/**
 * Apply a RealtimeOverlay to the snapshot's stop events: delays, cancellations, skipped stops
 * and platform changes. Pure: the snapshot is never modified; new columns are returned.
 *
 * - A cancelled trip can be neither boarded nor left.
 * - A skipped stop can be neither boarded nor left.
 * - Delays propagate the GTFS-realtime way: a stop without its own update inherits the last
 *   known delay of an earlier stop of the same trip; stops before the first update keep their
 *   planned times. Times are kept consistent (no stop departs before it arrives, no stop
 *   arrives before the previous one departed).
 * - `actual_platform_code` moves the stop to the platform with that code in the same complex:
 *   the planned platform itself when its code matches, else the only platform of the same mode
 *   with that code. An unknown or ambiguous code keeps the planned platform, reported as
 *   unconfirmed (never a silent pick).
 * - `arrivalKnown` marks stops whose arrival is covered by realtime: an update with a delay at
 *   this stop or at an earlier stop of the trip. Stops before the first update are not.
 * Trip ids the snapshot does not contain are ignored.
 */
import type { RealtimeOverlay, StopUpdate } from '@sprinter/contracts';
import type { TimetableSnapshot } from '../contracts.ts';

export interface EffectiveEvents {
  readonly arrival: Float64Array;
  readonly departure: Float64Array;
  readonly platformIdx: Int32Array;
  /** 1 = cannot board (planned pickup = 1, skipped, or cancelled). */
  readonly pickup: Uint8Array;
  /** 1 = cannot alight. */
  readonly dropOff: Uint8Array;
  readonly tripCancelled: Uint8Array;
  /** 1 when the overlay has an update for the trip (its platforms are confirmed). */
  readonly tripRealtime: Uint8Array;
  /** 1 when the overlay named a platform code this complex does not have (or ambiguously). */
  readonly platformUnresolved: Uint8Array;
  /** 1 when realtime covers this stop's arrival (a delay given here or at an earlier stop). */
  readonly arrivalKnown: Uint8Array;
}

export function plannedEvents(snapshot: TimetableSnapshot): EffectiveEvents {
  const e = snapshot.events;
  return {
    arrival: Float64Array.from(e.arrival),
    departure: Float64Array.from(e.departure),
    platformIdx: Int32Array.from(e.platformIdx),
    pickup: Uint8Array.from(e.pickup),
    dropOff: Uint8Array.from(e.dropOff),
    tripCancelled: new Uint8Array(snapshot.trips.length),
    tripRealtime: new Uint8Array(snapshot.trips.length),
    platformUnresolved: new Uint8Array(e.length),
    arrivalKnown: new Uint8Array(e.length),
  };
}

export function applyOverlay(
  snapshot: TimetableSnapshot,
  overlay: RealtimeOverlay,
  tripIndex: ReadonlyMap<string, number>,
): EffectiveEvents {
  const out = plannedEvents(snapshot);
  // complex|mode|code → platforms with that code (more than one = ambiguous).
  const platformsByCode = new Map<string, number[]>();
  snapshot.platforms.forEach((p, i) => {
    if (p.code !== null) {
      const key = `${p.complexIdx}|${p.mode}|${p.code}`;
      platformsByCode.set(key, [...(platformsByCode.get(key) ?? []), i]);
    }
  });
  const resolve = (plannedIdx: number, code: string): number | null => {
    const planned = snapshot.platforms[plannedIdx] as {
      complexIdx: number;
      mode: string;
      code: string | null;
    };
    if (planned.code === code) {
      return plannedIdx;
    }
    const candidates = platformsByCode.get(`${planned.complexIdx}|${planned.mode}|${code}`) ?? [];
    return candidates.length === 1 ? (candidates[0] as number) : null;
  };
  for (const update of overlay.trips) {
    const tripIdx = tripIndex.get(update.trip_id);
    const trip = tripIdx === undefined ? undefined : snapshot.trips[tripIdx];
    if (tripIdx === undefined || trip === undefined) {
      continue;
    }
    out.tripRealtime[tripIdx] = 1;
    const last = trip.firstEvent + trip.eventCount;
    if (update.cancelled) {
      out.tripCancelled[tripIdx] = 1;
      out.pickup.fill(1, trip.firstEvent, last);
      out.dropOff.fill(1, trip.firstEvent, last);
      continue;
    }
    const bySeq = new Map<number, StopUpdate>(update.stops.map((s) => [s.seq, s]));
    let delay = 0;
    let known = false;
    let previousDeparture = -Infinity;
    for (let ev = trip.firstEvent; ev < last; ev++) {
      const stop = bySeq.get(snapshot.events.seq[ev] as number);
      const arrivalDelay: number = stop?.arrival_delay_s ?? delay;
      const departureDelay: number = stop?.departure_delay_s ?? arrivalDelay;
      known ||= stop !== undefined && stop.arrival_delay_s !== null;
      out.arrivalKnown[ev] = known ? 1 : 0;
      known ||= stop !== undefined && stop.departure_delay_s !== null;
      delay = departureDelay;
      const arrival = Math.max(
        previousDeparture,
        (snapshot.events.arrival[ev] as number) + arrivalDelay,
      );
      const departure = Math.max(
        arrival,
        (snapshot.events.departure[ev] as number) + departureDelay,
      );
      out.arrival[ev] = arrival;
      out.departure[ev] = departure;
      previousDeparture = departure;
      if (stop?.skipped === true) {
        out.pickup[ev] = 1;
        out.dropOff[ev] = 1;
      }
      if (stop !== undefined && stop.actual_platform_code !== null) {
        const actual = resolve(
          snapshot.events.platformIdx[ev] as number,
          stop.actual_platform_code,
        );
        if (actual === null) {
          out.platformUnresolved[ev] = 1;
        } else {
          out.platformIdx[ev] = actual;
        }
      }
    }
  }
  return out;
}
