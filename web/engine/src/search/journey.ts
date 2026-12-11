/** Journeys: the rides of a search label chain, and Pareto filtering of journeys. */
import type { Label } from './raptor.ts';
import type { Timetable } from './timetable.ts';

export interface Ride {
  readonly trip: number;
  readonly boardEvent: number;
  readonly alightEvent: number;
}

export interface Journey {
  readonly rides: readonly Ride[];
  /** Departure of the first ride and arrival of the last (effective times). */
  readonly dep: number;
  readonly arr: number;
  readonly transfers: number;
  /** Worst slack band as the search saw it (0 when the pass ignores bands). */
  readonly band: number;
}

export function journeyOf(label: Label, tt: Timetable): Journey {
  const rides: Ride[] = [];
  for (let l: Label | null = label; l !== null && l.boardEvent >= 0; l = l.parent) {
    rides.push({ trip: l.trip, boardEvent: l.boardEvent, alightEvent: l.alightEvent });
  }
  rides.reverse();
  const first = rides[0] as Ride;
  return {
    rides,
    dep: tt.departure[first.boardEvent] as number,
    arr: label.arr,
    transfers: rides.length - 1,
    band: label.band,
  };
}

/**
 * a is at least as good as b: leaves no earlier, arrives no later, no more transfers (and band).
 * A journey leaving after the query window (`windowEnd`) never beats one leaving inside it.
 */
export function dominates(a: Journey, b: Journey, useBand: boolean, windowEnd = Infinity): boolean {
  return (
    a.dep >= b.dep &&
    a.arr <= b.arr &&
    a.transfers <= b.transfers &&
    (!useBand || a.band <= b.band) &&
    (a.dep <= windowEnd || b.dep > windowEnd)
  );
}

/** The non-dominated journeys; of equal ones the first (after sorting) is kept. */
export function pareto(
  journeys: readonly Journey[],
  useBand: boolean,
  windowEnd = Infinity,
): Journey[] {
  const sorted = [...journeys].sort(
    (a, b) => b.dep - a.dep || a.arr - b.arr || a.transfers - b.transfers || a.band - b.band,
  );
  const kept: Journey[] = [];
  for (const j of sorted) {
    if (!kept.some((k) => dominates(k, j, useBand, windowEnd))) {
      kept.push(j);
    }
  }
  return kept;
}
