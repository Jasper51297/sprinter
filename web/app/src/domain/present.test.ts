// @vitest-environment node
// Platform and ride labels for every mode, in both languages: a rail platform by its code, a metro
// platform without one, a tram stop with or without its code, and an unknown platform.
import type { SearchLookup } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { breakdownRows, platformLabel, tripLabel } from './present.ts';

const LOOKUP: SearchLookup = {
  complexes: { 0: { id: 'stoparea:gvc', iffCode: 'gvc', name: 'Den Haag Centraal' } },
  platforms: {
    0: { id: 'gvc-5', code: '5', complexIdx: 0, mode: 'rail' },
    1: { id: 'gvc-m', code: null, complexIdx: 0, mode: 'metro' },
    2: { id: 'gvc-tram-A', code: 'A', complexIdx: 0, mode: 'tram' },
    3: { id: 'gvc-tram', code: null, complexIdx: 0, mode: 'tram' },
    4: { id: 'gvc-r', code: null, complexIdx: 0, mode: 'rail' },
  },
  trips: {
    0: {
      id: 'tram-9@20261214',
      mode: 'tram',
      product: null,
      trainNumber: null,
      headsign: 'Scheveningen',
      serviceDate: '20261214',
    },
  },
};

const labels = (): string[] => [0, 1, 2, 3, 4, 9, null].map((i) => platformLabel(LOOKUP, i));

describe('platform labels', () => {
  it('names a tram stop by its code, or as a tram stop without one', () => {
    expect(labels()).toEqual([
      'platform 5',
      'metro platform',
      'stop A',
      'tram stop',
      'platform ?',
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
      'spoor ?',
      'spoor ?',
    ]);
  });

  it('names a tram ride by its mode when it has no product or number', () => {
    expect(tripLabel(LOOKUP, 0)).toBe('Tram');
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
