// @vitest-environment node
// Platform and ride labels for every mode, in both languages: a rail platform by its code, a metro
// platform without one, a tram or bus stop with or without its code, and an unknown platform; a
// metro, tram or bus ride by its line and where it goes, and a train with its line (decision D33).
import type { SearchLookup, TripInfo } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import {
  breakdownRows,
  platformLabel,
  rideLabel,
  safetyFlagText,
  stationIdText,
  tripLabel,
} from './present.ts';

const TRAM: TripInfo = {
  id: 'tram-9@20261214',
  mode: 'tram',
  product: null,
  line: '9',
  trainNumber: null,
  headsign: 'Scheveningen',
  serviceDate: '20261214',
};

const LOOKUP: SearchLookup = {
  complexes: { 0: { id: 'stoparea:gvc', iffCode: 'gvc', name: 'Den Haag Centraal' } },
  platforms: {
    0: { id: 'gvc-5', code: '5', complexIdx: 0, mode: 'rail' },
    1: { id: 'gvc-m', code: null, complexIdx: 0, mode: 'metro' },
    2: { id: 'gvc-tram-A', code: 'A', complexIdx: 0, mode: 'tram' },
    3: { id: 'gvc-tram', code: null, complexIdx: 0, mode: 'tram' },
    4: { id: 'gvc-r', code: null, complexIdx: 0, mode: 'rail' },
    5: { id: 'gvc-bus-B', code: 'B', complexIdx: 0, mode: 'bus' },
    6: { id: 'gvc-bus', code: null, complexIdx: 0, mode: 'bus' },
  },
  trips: {
    0: TRAM,
    1: { ...TRAM, id: 'bus-12@20261214', mode: 'bus', line: '12', headsign: 'Zeist Busstation' },
    2: { ...TRAM, id: 'bus@20261214', mode: 'bus', product: 'U-flex', line: null, headsign: null },
    3: {
      ...TRAM,
      id: 'ic-2811@20261214',
      mode: 'rail',
      product: 'Intercity',
      line: 'IC28',
      trainNumber: '2811',
      headsign: 'Utrecht Centraal',
    },
  },
};

const labels = (): string[] => [0, 1, 2, 3, 4, 5, 6, 9, null].map((i) => platformLabel(LOOKUP, i));

describe('platform labels', () => {
  it('names a tram or bus stop by its code, or as a tram or bus stop without one', () => {
    expect(labels()).toEqual([
      'platform 5',
      'metro platform',
      'stop A',
      'tram stop',
      'platform ?',
      'stop B',
      'bus stop',
      'platform ?',
      'platform ?',
    ]);
    setLanguageChoice('nl');
    expect(labels()).toEqual([
      'spoor 5',
      'metroperron',
      'perron A',
      'tramhalte',
      'spoor ?',
      'halte B',
      'bushalte',
      'spoor ?',
      'spoor ?',
    ]);
  });

  it('calls a tram stop a bus stop for a bus that uses it (a stop served by both)', () => {
    expect(platformLabel(LOOKUP, 3, 'bus')).toBe('bus stop');
    expect(platformLabel(LOOKUP, 2, 'bus')).toBe('stop A');
    expect(platformLabel(LOOKUP, 3, 'tram')).toBe('tram stop');
    expect(platformLabel(LOOKUP, 0, 'bus')).toBe('platform 5');
    setLanguageChoice('nl');
    expect(platformLabel(LOOKUP, 3, 'bus')).toBe('bushalte');
    expect(platformLabel(LOOKUP, 2, 'bus')).toBe('halte A');
  });

  it('names a tram or metro ride by its line, and its leg with where it goes', () => {
    expect(tripLabel(LOOKUP, 0)).toBe('Tram 9');
    expect(rideLabel(LOOKUP, 0)).toBe('Tram 9 → Scheveningen');
    const metro = { ...LOOKUP, trips: { 0: { ...TRAM, mode: 'metro', line: 'A' } as TripInfo } };
    expect(tripLabel(metro, 0)).toBe('Metro A');
    expect(rideLabel(metro, 0)).toBe('Metro A → Scheveningen');
    const plain = { ...LOOKUP, trips: { 0: { ...TRAM, line: null, headsign: null } } };
    expect([tripLabel(plain, 0), rideLabel(plain, 0)]).toEqual(['Tram', 'Tram']);
  });

  it('names a train by its line and number, and its leg with its product and direction', () => {
    expect(tripLabel(LOOKUP, 3)).toBe('IC28 2811');
    expect(rideLabel(LOOKUP, 3)).toBe('Intercity IC28 2811 → Utrecht Centraal');
    // Without a line (the server gives none for a short name without a digit): as before.
    const old = { ...LOOKUP, trips: { 0: { ...LOOKUP.trips[3], line: null } as TripInfo } };
    expect(tripLabel(old, 0)).toBe('Intercity 2811');
    expect(rideLabel(old, 0)).toBe('Intercity 2811 → Utrecht Centraal');
    setLanguageChoice('nl');
    expect(rideLabel(LOOKUP, 3)).toBe('Intercity IC28 2811 → Utrecht Centraal');
  });

  it('names a bus ride by its line, and a bus leg with where it goes', () => {
    expect(tripLabel(LOOKUP, 1)).toBe('Bus 12');
    expect(rideLabel(LOOKUP, 1)).toBe('Bus 12 → Zeist Busstation');
    expect([tripLabel(LOOKUP, 2), rideLabel(LOOKUP, 2)]).toEqual(['Bus', 'Bus']);
    expect(tripLabel(LOOKUP, 7)).toBe('Unknown train');
    // A search saved by an earlier app version has no line.
    const saved = { ...LOOKUP, trips: { 0: { ...TRAM, mode: 'bus' } as TripInfo } };
    delete (saved.trips[0] as Partial<TripInfo>).line;
    expect(rideLabel(saved, 0)).toBe('Bus → Scheveningen');
    setLanguageChoice('nl');
    expect(rideLabel(LOOKUP, 1)).toBe('Bus 12 → Zeist Busstation');
    expect(tripLabel(LOOKUP, 2)).toBe('Bus');
  });

  it('calls the gates row checking out and in, whichever modes the change is between', () => {
    const breakdown = {
      alight: 8,
      onPlatform: 6,
      horizontal: 40,
      vertical: 0,
      gates: 10,
      doorLead: 0,
      reserve: 3,
      calibration: 0,
    };
    const gates = (): string | undefined =>
      breakdownRows(breakdown).find((r) => r.key === 'gates')?.label;
    expect(gates()).toBe('Checking out and in');
    setLanguageChoice('nl');
    expect(gates()).toBe('Uit- en inchecken');
  });
});

describe('a station id shown when nothing names it', () => {
  it('shows a plain id, and "Unknown station" for anything else', () => {
    expect(stationIdText('stoparea:12345')).toBe('stoparea:12345');
    expect(stationIdText('stoparea:1\u202egnp.exe')).toBe('Unknown station');
    expect(stationIdText('stop area')).toBe('Unknown station');
    expect(stationIdText('x'.repeat(101))).toBe('Unknown station');
    expect(stationIdText('')).toBe('Unknown station');
    setLanguageChoice('nl');
    expect(stationIdText('\u200b')).toBe('Onbekend station');
  });
});

describe('the safety flags of a walk', () => {
  it('tells train tracks at a level crossing from tram tracks, in both languages', () => {
    const all = () =>
      (['level_crossing', 'tram_tracks', 'crowded', 'narrow_platform'] as const).map(
        safetyFlagText,
      );
    expect(all()).toEqual([
      'Level crossing over train tracks',
      'Crosses tram tracks',
      'Often crowded',
      'Narrow platform',
    ]);
    setLanguageChoice('nl');
    expect(all()).toEqual([
      'Overweg over het spoor',
      'Steekt tramsporen over',
      'Vaak druk',
      'Smal perron',
    ]);
  });
});
