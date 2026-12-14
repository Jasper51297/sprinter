/**
 * The search screen's time picker: a day (Today, Tomorrow, then each later day the timetable
 * covers) and an hour and minute in 5-minute steps, in Amsterdam time (CLAUDE.md rule 1). It
 * starts at the next 5-minute mark; "Now" searches from the exact current time instead.
 */
import type { Epoch } from '../engine/api.ts';
import { amsterdamParts, amsterdamToEpoch } from './time.ts';

export const MINUTE_STEP = 5;
export const PICKER_HOURS: readonly number[] = Array.from({ length: 24 }, (_, h) => h);
export const PICKER_MINUTES: readonly number[] = Array.from(
  { length: 60 / MINUTE_STEP },
  (_, i) => i * MINUTE_STEP,
);

/** A day ('YYYYMMDD', the Amsterdam calendar) and a time on it. */
export interface PickedTime {
  readonly date: string;
  readonly hour: number;
  readonly minute: number;
}

const pad = (n: number): string => String(n).padStart(2, '0');

function dateOf(year: number, month: number, day: number): string {
  // Calendar arithmetic in UTC: 32 December becomes 1 January.
  const d = new Date(Date.UTC(year, month - 1, day));
  return `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}`;
}

/** The first 5-minute mark at or after `now` (08:02 → 08:05, 08:05:00 → 08:05). */
export function nextMark(now: Epoch): Epoch {
  const step = MINUTE_STEP * 60;
  return Math.ceil(now / step) * step;
}

/** Where the picker starts: the next 5-minute mark, on its day. */
export function defaultPick(now: Epoch): PickedTime {
  const p = amsterdamParts(nextMark(now));
  return { date: dateOf(p.year, p.month, p.day), hour: p.hour, minute: p.minute };
}

/** The departure a pick stands for. */
export function pickEpoch(pick: PickedTime): Epoch {
  return amsterdamToEpoch(
    Number(pick.date.slice(0, 4)),
    Number(pick.date.slice(4, 6)),
    Number(pick.date.slice(6, 8)),
    pick.hour,
    pick.minute,
  );
}

/** A day the picker offers. */
export interface PickerDay {
  readonly date: string;
  readonly kind: 'today' | 'tomorrow' | 'later';
}

/** Today, tomorrow, then each later day of `serviceDates` ('YYYYMMDD'), in order. */
export function pickerDays(now: Epoch, serviceDates: readonly string[]): PickerDay[] {
  const p = amsterdamParts(now);
  const today = dateOf(p.year, p.month, p.day);
  const tomorrow = dateOf(p.year, p.month, p.day + 1);
  const later = [...new Set(serviceDates)].filter((d) => d > tomorrow).sort();
  return [
    { date: today, kind: 'today' },
    { date: tomorrow, kind: 'tomorrow' },
    ...later.map((date): PickerDay => ({ date, kind: 'later' })),
  ];
}

/** "08", "05": how the hour and minute selects show a number. */
export const twoDigits = pad;
