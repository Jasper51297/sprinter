import { describe, expect, it } from 'vitest';
import { isCovered, timetableCoverage } from './coverage.ts';
import { amsterdamToEpoch } from './time.ts';

const FIVE = ['20261214', '20261215', '20261216', '20261217', '20261218'];

describe('timetable coverage', () => {
  it('labels the first and last day and bounds the date picker', () => {
    expect(timetableCoverage(FIVE)).toEqual({
      label: 'Mon 14 Dec – Fri 18 Dec',
      min: '2026-12-14T00:00',
      max: '2026-12-18T23:59',
    });
  });

  it('sorts the dates and handles a single day', () => {
    expect(timetableCoverage(['20261215', '20261214'])?.label).toBe('Mon 14 Dec – Tue 15 Dec');
    expect(timetableCoverage(['20261214'])?.label).toBe('Mon 14 Dec');
  });

  it('has no limit when the server reports no service dates', () => {
    expect(timetableCoverage([])).toBeNull();
    expect(isCovered([], amsterdamToEpoch(2030, 1, 1, 8, 0))).toBe(true);
  });

  it('accepts departures on covered Amsterdam days only', () => {
    expect(isCovered(FIVE, amsterdamToEpoch(2026, 12, 14, 0, 0))).toBe(true);
    expect(isCovered(FIVE, amsterdamToEpoch(2026, 12, 18, 23, 59))).toBe(true);
    expect(isCovered(FIVE, amsterdamToEpoch(2026, 12, 13, 23, 59))).toBe(false);
    expect(isCovered(FIVE, amsterdamToEpoch(2026, 12, 19, 0, 0))).toBe(false);
  });
});
