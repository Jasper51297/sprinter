/**
 * Baseline comparison (definition of done #3): does our pass 1 (official-style rules) give the
 * same itineraries as NS's own planner?
 *
 * For each recording we search the same station pair over the departure window NS answered
 * for, keep our *baseline* itineraries that use trains only (NS was asked train-only) and leave
 * inside that window, and compare the two sets by (departure, arrival, number of transfers).
 * Train numbers are kept for display only: combined trains run under two numbers with identical
 * times (e.g. 6166 and 28566), so the same journey can carry different numbers.
 * A pair agrees when at most `tolerance` itineraries differ (the symmetric difference).
 *
 * Each difference is classified: `nsFaster` means NS reaches the destination earlier than any of
 * our itineraries leaving at that time (we would be missing a connection: an engine bug), while
 * `oursFaster` means we accept a change NS refuses (expected while NS's per-station change times
 * from IFF are not loaded and pass 1 uses the 180 s default).
 */
import type { BaselineRecording } from '@sprinter/contracts';
import {
  DEFAULT_PROFILES,
  type Engine,
  type Itinerary,
  type TimetableSnapshot,
} from '@sprinter/engine';

export interface BaselineComparison {
  readonly file: string;
  readonly agree: boolean;
  /** NS has an itinerary arriving earlier than all of ours that leave at the same time. */
  readonly nsFaster: boolean;
  /** We have an itinerary arriving earlier than all of NS's that leave at the same time. */
  readonly oursFaster: boolean;
  /** How many itineraries may be unmatched for the recording to agree. */
  readonly tolerance: number;
  /** NS itineraries we did not produce. */
  readonly missing: readonly string[];
  /** Our itineraries NS did not produce. */
  readonly extra: readonly string[];
  readonly detail: string | null;
}

export function itineraryKey(
  departure: number,
  arrival: number,
  trains: readonly (string | null)[],
): string {
  return `${departure}|${arrival}|${trains.map((t) => t ?? '?').join('>')}`;
}

/** Identity used for agreement: departure, arrival and number of rides. */
function identity(key: string): string {
  const [dep, arr, trains] = key.split('|');
  return `${dep}|${arr}|${(trains ?? '').split('>').length}`;
}

function earliestArrivalByDeparture(keys: readonly string[]): Map<string, number> {
  const best = new Map<string, number>();
  for (const key of keys) {
    const [dep, arr] = key.split('|');
    const a = Number(arr);
    if (dep !== undefined && a < (best.get(dep) ?? Infinity)) {
      best.set(dep, a);
    }
  }
  return best;
}

function ourKey(it: Itinerary): string | null {
  const rides = it.legs.filter((leg) => leg.kind === 'ride');
  if (rides.some((leg) => leg.kind === 'ride' && leg.mode !== 'rail')) {
    return null; // NS answered train-only; itineraries using metro are not comparable
  }
  return itineraryKey(
    it.departure,
    it.arrival,
    rides.map((leg) => (leg.kind === 'ride' ? leg.trainNumber : null)),
  );
}

export function compareRecording(
  file: string,
  rec: BaselineRecording,
  snapshot: TimetableSnapshot,
  engine: Engine,
  tolerance = 1,
): BaselineComparison {
  const complex = (code: string) =>
    snapshot.complexes.find((c) => c.iffCode?.toLowerCase() === code.toLowerCase());
  const from = complex(rec.from_station);
  const to = complex(rec.to_station);
  if (from === undefined || to === undefined) {
    return { ...NO_RESULT, file, tolerance, detail: 'station not in snapshot' };
  }
  if (rec.itineraries.length === 0) {
    return { ...NO_RESULT, file, tolerance, detail: 'NS returned no itineraries' };
  }
  const departures = rec.itineraries.map((i) => i.departure);
  const first = Math.min(...departures);
  const last = Math.max(...departures);
  const maxTransfers = Math.max(4, ...rec.itineraries.map((i) => i.transfers + 1));
  const result = engine.search({
    from: from.id,
    to: to.id,
    departAfter: first,
    windowS: last - first,
    profile: DEFAULT_PROFILES.running,
    maxTransfers,
  });
  const ns = rec.itineraries.map((i) => itineraryKey(i.departure, i.arrival, i.train_numbers));
  const ours = result.baseline
    .filter((it) => it.departure >= first && it.departure <= last)
    .map(ourKey)
    .filter((k): k is string => k !== null);
  const nsIds = new Set(ns.map(identity));
  const ourIds = new Set(ours.map(identity));
  const missing = [...new Set(ns)].filter((k) => !ourIds.has(identity(k)));
  const extra = [...new Set(ours)].filter((k) => !nsIds.has(identity(k)));
  const nsBest = earliestArrivalByDeparture(ns);
  const ourBest = earliestArrivalByDeparture(ours);
  return {
    file,
    agree: missing.length + extra.length <= tolerance,
    nsFaster: arrivesEarlier(nsBest, ourBest),
    oursFaster: arrivesEarlier(ourBest, nsBest),
    tolerance,
    missing,
    extra,
    detail: null,
  };
}

/** True if, for some departure both sides offer, `a` arrives earlier than `b`. */
function arrivesEarlier(a: Map<string, number>, b: Map<string, number>): boolean {
  return [...a].some(([dep, arr]) => {
    const other = b.get(dep);
    return other !== undefined && arr < other;
  });
}

const NO_RESULT = {
  agree: false,
  nsFaster: false,
  oursFaster: false,
  missing: [],
  extra: [],
} as const;

/** Human-readable 'HH:MM→HH:MM 3567>2818' from a key, in Europe/Amsterdam (display only). */
export function describeKey(key: string, formatTime: (epoch: number) => string): string {
  const [dep, arr, trains] = key.split('|');
  return `${formatTime(Number(dep))}→${formatTime(Number(arr))} ${trains ?? ''}`;
}

/**
 * The comparison the recordings were judged by, e.g. 'at most 1 unmatched itinerary; matched by
 * departure, arrival and number of rides'.
 */
export function agreement(tolerances: readonly number[]): string {
  const ts = [...new Set(tolerances)].sort((a, b) => a - b);
  const noun = ts.length === 1 && ts[0] === 1 ? 'itinerary' : 'itineraries';
  return (
    `at most ${ts.join(' or ')} unmatched ${noun}; ` +
    'matched by departure, arrival and number of rides'
  );
}

export function formatBaseline(
  results: readonly BaselineComparison[],
  formatTime: (epoch: number) => string,
  shown = 8,
): string {
  if (results.length === 0) {
    return 'baseline skipped: no NS recordings (make verify-record)';
  }
  const agree = results.filter((r) => r.agree).length;
  const differ = results.filter((r) => !r.agree);
  const nsFaster = differ.filter((r) => r.nsFaster).length;
  const oursFaster = differ.filter((r) => r.oursFaster).length;
  const lines = [
    `baseline ${results.length} NS recordings: ${agree} agree ` +
      `(${agreement(results.map((r) => r.tolerance))}), ${differ.length} differ (target: all)`,
    `         of those: ${oursFaster} where we accept a change NS refuses (NS change times not ` +
      `loaded yet), ${nsFaster} where NS is faster (would be a missed connection)`,
  ];
  for (const r of differ.slice(0, shown)) {
    const parts = [
      ...(r.detail === null ? [] : [r.detail]),
      ...(r.nsFaster ? ['NS FASTER'] : []),
      ...r.missing.map((k) => `NS only ${describeKey(k, formatTime)}`),
      ...r.extra.map((k) => `ours only ${describeKey(k, formatTime)}`),
    ];
    lines.push(`  DIFF    ${r.file}: ${parts.join('; ')}`);
  }
  return lines.join('\n');
}
