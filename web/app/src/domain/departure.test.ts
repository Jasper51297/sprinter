// @vitest-environment node
// The time picker: 5-minute steps, starting at the next mark, the days it offers, and Amsterdam
// wall-clock time turned into an epoch, also across midnight and on DST days (CLAUDE.md rule 2).
import { describe, expect, it } from 'vitest';
import {
  defaultPick,
  hourExists,
  nextMark,
  PICKER_HOURS,
  PICKER_MINUTES,
  pickEpoch,
  pickerDays,
} from './departure.ts';
import { amsterdamToEpoch } from './time.ts';

describe('the time picker', () => {
  it('offers every hour and the minutes in 5-minute steps', () => {
    expect(PICKER_HOURS).toHaveLength(24);
    expect(PICKER_MINUTES).toEqual([0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55]);
  });

  it('starts at the next 5-minute mark', () => {
    const at = (h: number, m: number, s = 0) => amsterdamToEpoch(2026, 12, 14, h, m) + s;
    expect(nextMark(at(8, 2))).toBe(at(8, 5));
    expect(nextMark(at(8, 5))).toBe(at(8, 5));
    expect(nextMark(at(8, 5, 1))).toBe(at(8, 10));
    expect(defaultPick(at(8, 2))).toEqual({ date: '20261214', hour: 8, minute: 5 });
    expect(defaultPick(at(8, 57, 30))).toEqual({ date: '20261214', hour: 9, minute: 0 });
    // Just before midnight the next mark is tomorrow.
    expect(defaultPick(at(23, 58))).toEqual({ date: '20261215', hour: 0, minute: 0 });
  });

  it('turns a pick into Amsterdam time, also on DST days', () => {
    expect(pickEpoch({ date: '20261214', hour: 9, minute: 35 })).toBe(
      Date.UTC(2026, 11, 14, 8, 35) / 1000,
    );
    // Summer time (UTC+2) after the last Sunday of March 2027 (28 March).
    expect(pickEpoch({ date: '20270328', hour: 9, minute: 0 })).toBe(
      Date.UTC(2027, 2, 28, 7, 0) / 1000,
    );
    expect(pickEpoch({ date: '20270327', hour: 9, minute: 0 })).toBe(
      Date.UTC(2027, 2, 27, 8, 0) / 1000,
    );
  });

  it('offers today, tomorrow, then each later day the timetable covers', () => {
    const now = amsterdamToEpoch(2026, 12, 14, 8, 0);
    expect(pickerDays(now, ['20261214', '20261215', '20261216', '20261213'])).toEqual([
      { date: '20261214', kind: 'today' },
      { date: '20261215', kind: 'tomorrow' },
      { date: '20261216', kind: 'later' },
    ]);
    // Tomorrow over a month and year end; no timetable days known.
    expect(pickerDays(amsterdamToEpoch(2026, 12, 31, 23, 30), [])).toEqual([
      { date: '20261231', kind: 'today' },
      { date: '20270101', kind: 'tomorrow' },
    ]);
  });
});

describe('the nights the clocks change (CLAUDE.md rule 2)', () => {
  const utc = (iso: string) => Date.parse(iso) / 1000;

  it('autumn (25 Oct 2026): 02:00–02:59 happens twice; the picker means the first time', () => {
    // 02:30 summer time (UTC+2) comes first, an hour before 02:30 winter time (UTC+1).
    expect(pickEpoch({ date: '20261025', hour: 2, minute: 30 })).toBe(utc('2026-10-25T00:30:00Z'));
    expect(pickEpoch({ date: '20261025', hour: 1, minute: 55 })).toBe(utc('2026-10-24T23:55:00Z'));
    expect(pickEpoch({ date: '20261025', hour: 3, minute: 0 })).toBe(utc('2026-10-25T02:00:00Z'));
    expect(hourExists('20261025', 2)).toBe(true);
  });

  it('spring (28 Mar 2027): 02:00–02:59 does not exist; that hour cannot be picked', () => {
    expect(hourExists('20270328', 2)).toBe(false);
    expect(hourExists('20270328', 1)).toBe(true);
    expect(hourExists('20270328', 3)).toBe(true);
    expect(pickEpoch({ date: '20270328', hour: 2, minute: 30 })).toBeNull();
    expect(pickEpoch({ date: '20270328', hour: 1, minute: 55 })).toBe(utc('2027-03-28T00:55:00Z'));
    expect(pickEpoch({ date: '20270328', hour: 3, minute: 0 })).toBe(utc('2027-03-28T01:00:00Z'));
    // A day without a change has every hour.
    expect(PICKER_HOURS.every((h) => hourExists('20261214', h))).toBe(true);
  });
});
