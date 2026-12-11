import { describe, expect, it } from 'vitest';
import {
  amsterdamLocal,
  amsterdamOffsetS,
  civilFromDays,
  daysFromCivil,
  formatLocalTime,
  timeBucket,
  weekdayOfDays,
} from './amsterdam.ts';

const utc = (y: number, mo: number, d: number, h = 0, mi = 0) =>
  daysFromCivil(y, mo, d) * 86400 + h * 3600 + mi * 60;

describe('civil dates', () => {
  it('round-trips days and dates, including leap days and centuries', () => {
    for (const [y, m, d] of [
      [1970, 1, 1],
      [2000, 2, 29],
      [2026, 12, 14],
      [2100, 3, 1],
      [1969, 12, 31],
    ] as const) {
      expect(civilFromDays(daysFromCivil(y, m, d))).toEqual({ year: y, month: m, day: d });
    }
    expect(daysFromCivil(1970, 1, 1)).toBe(0);
  });

  it('knows the weekday (0 = Sunday)', () => {
    expect(weekdayOfDays(0)).toBe(4); // Thursday 1970-01-01
    expect(weekdayOfDays(daysFromCivil(2026, 12, 14))).toBe(1); // Monday
    expect(weekdayOfDays(-1)).toBe(3);
  });
});

describe('Europe/Amsterdam offset', () => {
  it('switches on the last Sunday of March and October at 01:00 UTC', () => {
    // 2026: 29 March and 25 October.
    expect(amsterdamOffsetS(utc(2026, 3, 29, 0, 59))).toBe(3600);
    expect(amsterdamOffsetS(utc(2026, 3, 29, 1, 0))).toBe(7200);
    expect(amsterdamOffsetS(utc(2026, 10, 25, 0, 59))).toBe(7200);
    expect(amsterdamOffsetS(utc(2026, 10, 25, 1, 0))).toBe(3600);
    expect(amsterdamOffsetS(utc(2026, 12, 14, 7, 3))).toBe(3600);
    // 2027: 28 March (a December year boundary on the way).
    expect(amsterdamOffsetS(utc(2027, 3, 28, 1, 0))).toBe(7200);
  });

  it('gives local wall-clock parts and HH:MM', () => {
    const t = utc(2026, 12, 14, 7, 3); // 08:03 local
    expect(amsterdamLocal(t)).toEqual({
      year: 2026,
      month: 12,
      day: 14,
      weekday: 1,
      secondOfDay: 8 * 3600 + 3 * 60,
    });
    expect(formatLocalTime(t)).toBe('08:03');
    expect(formatLocalTime(utc(2026, 7, 1, 22, 30))).toBe('00:30'); // summer, next day
  });
});

describe('time buckets', () => {
  it('splits weekdays into peak and off-peak, and has a weekend', () => {
    expect(timeBucket(utc(2026, 12, 14, 5, 29))).toBe('weekday-offpeak'); // 06:29
    expect(timeBucket(utc(2026, 12, 14, 5, 30))).toBe('weekday-peak'); // 06:30
    expect(timeBucket(utc(2026, 12, 14, 7, 59))).toBe('weekday-peak'); // 08:59
    expect(timeBucket(utc(2026, 12, 14, 8, 0))).toBe('weekday-offpeak'); // 09:00
    expect(timeBucket(utc(2026, 12, 14, 15, 0))).toBe('weekday-peak'); // 16:00
    expect(timeBucket(utc(2026, 12, 14, 17, 30))).toBe('weekday-offpeak'); // 18:30
    expect(timeBucket(utc(2026, 12, 12, 8, 0))).toBe('weekend'); // Saturday
    expect(timeBucket(utc(2026, 12, 13, 8, 0))).toBe('weekend'); // Sunday
  });
});
