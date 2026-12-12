/**
 * Test fixtures without any UI: fixed clocks, a fresh IndexedDB per test, and the recorded
 * server answer `data/fixtures/snapshots/sample-search.json` (a real `POST /api/search` answer:
 * Schiedam Centrum → Utrecht Centraal, Monday 14 December 2026 08:00, Running profile).
 */
import type { SearchView, StationOption, StatusView } from '@sprinter/contracts';
import sampleSearch from '../../../../data/fixtures/snapshots/sample-search.json';
import type { Epoch } from '../engine/api.ts';
import { amsterdamToEpoch } from '../domain/time.ts';
import { openStore, type Store } from '../storage/db.ts';

/** Friday 11 December 2026, 14:00 in Amsterdam (13:00 UTC). */
export const T0: Epoch = amsterdamToEpoch(2026, 12, 11, 14, 0);

export const SAMPLE = sampleSearch as SearchView;

/** Monday 14 December 2026, 07:55 in Amsterdam: five minutes before the sample's departure. */
export const SAMPLE_NOW: Epoch = SAMPLE.query.departAfter - 300;

/** The sample's stations plus a few more, sorted by name (as `/api/station-options` sorts). */
export const STATIONS: readonly StationOption[] = [
  ...Object.values(SAMPLE.lookup.complexes)
    .filter((c) => c !== undefined)
    .map((c) => ({ id: c.id, name: c.name, code: c.iffCode })),
  { id: 'stoparea:asd', name: 'Amsterdam Centraal', code: 'asd' },
  { id: 'stoparea:rtb', name: 'Rotterdam Blaak', code: 'rtb' },
].sort((a, b) => a.name.localeCompare(b.name, 'nl'));

/** `/api/status` for the sample's snapshot: two service days, everything loaded. */
export const SAMPLE_STATUS: StatusView = {
  snapshotId: SAMPLE.snapshotId,
  timetable: {
    source: 'network',
    builtAt: SAMPLE_NOW - 3 * 3600,
    ageS: 3 * 3600,
    validFrom: SAMPLE_NOW - 8 * 3600,
    validTo: SAMPLE_NOW + 40 * 3600,
    serviceDates: ['20261214', '20261215'],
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

export const TOKEN = 'device-token-for-tests';

let dbCounter = 0;

export function freshDbName(): string {
  dbCounter += 1;
  return `sprinter-test-${dbCounter}-${Math.random().toString(36).slice(2)}`;
}

export async function freshStore(): Promise<Store> {
  return openStore(freshDbName());
}
