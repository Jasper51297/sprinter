import { describe, expect, it } from 'vitest';
import {
  amsterdamDate,
  amsterdamOffsetS,
  amsterdamToEpoch,
  formatAge,
  formatClock,
  formatCountdown,
  formatDuration,
  formatSignedMinutes,
  formatSignedSeconds,
  parseLocalDateTime,
  toLocalDateTimeValue,
} from './time.ts';

describe('Amsterdam time', () => {
  it('converts wall-clock time in winter (UTC+1) and summer (UTC+2)', () => {
    expect(amsterdamToEpoch(2026, 12, 11, 14, 0)).toBe(Date.UTC(2026, 11, 11, 13, 0) / 1000);
    expect(amsterdamToEpoch(2026, 7, 1, 14, 0)).toBe(Date.UTC(2026, 6, 1, 12, 0) / 1000);
    expect(amsterdamOffsetS(Date.UTC(2026, 11, 11) / 1000)).toBe(3600);
    expect(amsterdamOffsetS(Date.UTC(2026, 6, 1) / 1000)).toBe(7200);
  });

  it('handles the DST days (last Sunday of March and October)', () => {
    // 29 March 2026: 02:00 → 03:00. 03:30 local is 01:30 UTC.
    expect(amsterdamToEpoch(2026, 3, 29, 3, 30)).toBe(Date.UTC(2026, 2, 29, 1, 30) / 1000);
    // 25 October 2026: 03:00 → 02:00. 12:00 local is 11:00 UTC.
    expect(amsterdamToEpoch(2026, 10, 25, 12, 0)).toBe(Date.UTC(2026, 9, 25, 11, 0) / 1000);
  });

  it('round-trips the datetime-local input value', () => {
    const e = amsterdamToEpoch(2026, 12, 11, 23, 59);
    expect(toLocalDateTimeValue(e)).toBe('2026-12-11T23:59');
    expect(parseLocalDateTime('2026-12-11T23:59')).toBe(e);
    expect(parseLocalDateTime('nonsense')).toBeNull();
  });

  it('gives the Amsterdam calendar date, not the UTC one', () => {
    // 23:30 UTC on 11 Dec is 00:30 on 12 Dec in Amsterdam.
    expect(amsterdamDate(Date.UTC(2026, 11, 11, 23, 30) / 1000)).toBe('20261212');
    expect(formatClock(Date.UTC(2026, 11, 11, 23, 30) / 1000)).toBe('00:30');
  });
});

describe('formatting', () => {
  it('formats durations, signed values, countdowns and ages', () => {
    expect(formatDuration(45)).toBe('45 s');
    expect(formatDuration(540)).toBe('9 min');
    expect(formatDuration(3900)).toBe('1 h 05 min');
    expect(formatDuration(-120)).toBe('−2 min');
    expect(formatSignedSeconds(34.4)).toBe('+34 s');
    expect(formatSignedSeconds(-6)).toBe('−6 s');
    expect(formatSignedMinutes(1320)).toBe('+22 min');
    expect(formatSignedMinutes(-540)).toBe('−9 min');
    expect(formatSignedMinutes(20)).toBe('0 min');
    expect(formatCountdown(125)).toBe('2:05');
    expect(formatCountdown(-5)).toBe('−0:05');
    expect(formatAge(30)).toBe('just now');
    expect(formatAge(600)).toBe('10 min old');
    expect(formatAge(7200)).toBe('2 h old');
    expect(formatAge(3 * 86400)).toBe('3 days old');
  });
});
