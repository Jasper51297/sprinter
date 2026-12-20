/**
 * Test fixtures without any UI: fixed clocks, a fresh IndexedDB per test, and two recorded
 * server answers:
 *
 * - `data/fixtures/snapshots/sample-search.json` (`make codegen`): a real `POST /api/search`
 *   answer, Schiedam Centrum → Utrecht Centraal, Monday 14 December 2026, leaving after 08:00,
 *   Running profile;
 * - `data/fixtures/snapshots/sample-arrive-by.json` (`make codegen`): the same question
 *   arriving by 09:00, asked at 05:00: two official options (07:38 → 08:59 direct, 08:10 → 08:57
 *   with one change) and one bet (08:14 → 08:57, leaving 4 min later, 12 min late if missed).
 */
import type { Itinerary, SearchView, StationOption, StatusView } from '@sprinter/contracts';
import sampleSearch from '../../../../data/fixtures/snapshots/sample-search.json';
import sampleArriveBy from '../../../../data/fixtures/snapshots/sample-arrive-by.json';
import { stationOptions } from './stations.ts';
import type { Epoch } from '../engine/api.ts';
import { amsterdamToEpoch } from '../domain/time.ts';
import { openStore, type Store } from '../storage/db.ts';

/** Friday 11 December 2026, 14:00 in Amsterdam (13:00 UTC). */
export const T0: Epoch = amsterdamToEpoch(2026, 12, 11, 14, 0);

export const SAMPLE = sampleSearch as SearchView;
export const SAMPLE_ARRIVE_BY = sampleArriveBy as SearchView;

/**
 * The sample's bet most tests open: the one with the best chance (08:59 → 09:42, a free bet,
 * 79 %). Bets come in departure order (decision M17), so it is the last of the four.
 */
export const BEST_BET: number = SAMPLE.result.aggressive.reduce(
  (best, it, i, all) => ((it.bet?.pMake ?? -1) > (all[best]?.bet?.pMake ?? -1) ? i : best),
  0,
);

/** Monday 14 December 2026, 07:55 in Amsterdam: five minutes before the sample's departure. */
export const SAMPLE_NOW: Epoch = (SAMPLE.query.departAfter ?? 0) - 300;

/** The sample's arrive-by deadline: Monday 14 December 2026, 09:00 in Amsterdam. */
export const SAMPLE_DEADLINE: Epoch = SAMPLE_ARRIVE_BY.deadline ?? 0;

/** The sample's stations plus a few more, sorted by name (as `/api/station-options` sorts). */
export const STATIONS: readonly StationOption[] = stationOptions(
  Object.values(SAMPLE.lookup.complexes).filter((c) => c !== undefined),
);

/** `/api/status` for the sample's snapshot: two service days, everything loaded, and the four
 * modes the station list holds. */
export const SAMPLE_STATUS: StatusView = {
  snapshotId: SAMPLE.snapshotId,
  timetable: {
    source: 'network',
    builtAt: SAMPLE_NOW - 3 * 3600,
    ageS: 3 * 3600,
    validFrom: SAMPLE_NOW - 8 * 3600,
    validTo: SAMPLE_NOW + 40 * 3600,
    serviceDates: ['20261214', '20261215'],
    modes: ['bus', 'metro', 'rail', 'tram'],
  },
  stations: { source: 'network', builtAt: null, ageS: null },
  delays: { source: 'network', builtAt: SAMPLE_NOW - 7 * 86400, ageS: 7 * 86400 },
  doorCloseLeadS: { rail: 20, metro: 20 },
  attribution: [
    'Timetable: GTFS-NL by OVapi (gtfs.ovapi.nl), from NDOV Loket data, CC0-1.0.',
    'Delay history: Rijden de Treinen, CC BY 4.0.',
    'Station maps: © OpenStreetMap contributors, ODbL.',
  ],
  engineState: 'ready',
  engineReady: true,
  serverTime: SAMPLE_NOW,
  realtime: { kind: 'planned', reason: 'unavailable' },
  overlayAsOf: null,
  calibration: {
    learning: 'on',
    inUse: false,
    outcomesUsed: 0,
    effectiveOutcomes: 0,
    updating: false,
  },
};

/** `it` `by` seconds later, on other trips (so it is another itinerary: decision M20). */
export function shiftItinerary(it: Itinerary, by: number): Itinerary {
  return {
    ...it,
    departure: it.departure + by,
    arrival: it.arrival + by,
    legs: it.legs.map((leg) =>
      leg.kind === 'ride'
        ? {
            ...leg,
            tripId: `${leg.tripId}+${by}`,
            departure: leg.departure + by,
            arrival: leg.arrival + by,
          }
        : leg,
    ),
  };
}

/**
 * `view` as if the server answered the question `by` seconds later: its time, window and every
 * option shifted, the options on other trips. Used for the pages "Earlier" and "Later" add.
 */
export function shiftAnswer(view: SearchView, by: number): SearchView {
  const w = view.result.window;
  return {
    ...view,
    query: { ...view.query, departAfter: (view.query.departAfter ?? 0) + by, earlierS: 0 },
    result: {
      ...view.result,
      window: w === null ? null : { start: w.start + by, end: w.end + by },
      baseline: view.result.baseline.map((it) => shiftItinerary(it, by)),
      aggressive: view.result.aggressive.map((it) => shiftItinerary(it, by)),
    },
  };
}

export const TOKEN = 'device-token-for-tests';

let dbCounter = 0;

export function freshDbName(): string {
  dbCounter += 1;
  return `sprinter-test-${dbCounter}-${Math.random().toString(36).slice(2)}`;
}

export async function freshStore(): Promise<Store> {
  return openStore(freshDbName());
}
