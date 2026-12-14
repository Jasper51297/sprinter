/**
 * The search screen's time picker: a day (Today, Tomorrow, then each later day the timetable
 * covers) and an hour and minute in 5-minute steps, in Amsterdam time (CLAUDE.md rule 1). It
 * starts at the next 5-minute mark; "Now" searches from the exact current time instead.
 *
 * On the nights the clocks change (CLAUDE.md rule 2): in autumn 02:00–02:59 happens twice, and a
 * pick means the first time (summer time); in spring 02:00–02:59 does not exist, so that hour
 * cannot be picked on that day (`hourExists`).
 */
import type { Epoch } from '../engine/api.ts';
import { amsterdamParts } from './time.ts';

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

/** The moments Amsterdam's clock shows this time, earliest first: none, one, or two. */
function moments(pick: PickedTime): Epoch[] {
  const y = Number(pick.date.slice(0, 4));
  const m = Number(pick.date.slice(4, 6));
  const d = Number(pick.date.slice(6, 8));
  const asUtc = Date.UTC(y, m - 1, d, pick.hour, pick.minute) / 1000;
  // Amsterdam is UTC+2 in summer and UTC+1 in winter.
  return [asUtc - 7200, asUtc - 3600].filter((e) => {
    const p = amsterdamParts(e);
    return (
      p.year === y &&
      p.month === m &&
      p.day === d &&
      p.hour === pick.hour &&
      p.minute === pick.minute
    );
  });
}

/** The departure a pick stands for (the first, when the clock shows it twice); null when that
 * time does not exist (the hour the clocks skip in spring). */
export function pickEpoch(pick: PickedTime): Epoch | null {
  return moments(pick)[0] ?? null;
}

/** The pick, moved to the next hour when its hour is the one the clocks skip in spring. */
export function existingPick(pick: PickedTime): PickedTime {
  return hourExists(pick.date, pick.hour) ? pick : { ...pick, hour: pick.hour + 1 };
}

/** False for the hour the clocks skip on the spring night. */
export function hourExists(date: string, hour: number): boolean {
  return moments({ date, hour, minute: 0 }).length > 0;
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
