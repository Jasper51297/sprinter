/**
 * Europe/Amsterdam local time from a UTC epoch, without `Date` (the engine never reads a clock
 * or a time-zone database).
 *
 * The EU rule is fixed: summer time (UTC+2) runs from the last Sunday of March 01:00 UTC to the
 * last Sunday of October 01:00 UTC; the rest of the year is UTC+1. Local time is only used to
 * pick a time-of-day bucket (risk and calibration) and to write readable messages.
 */
import type { Epoch } from '../contracts.ts';

const DAY_S = 86400;

/** Days since 1970-01-01 for a proleptic Gregorian date (H. Hinnant's algorithm). */
export function daysFromCivil(year: number, month: number, day: number): number {
  const y = month <= 2 ? year - 1 : year;
  const era = Math.floor(y / 400);
  const yoe = y - era * 400;
  const doy = Math.floor((153 * (month + (month > 2 ? -3 : 9)) + 2) / 5) + day - 1;
  const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146097 + doe - 719468;
}

/** The inverse of `daysFromCivil`. */
export function civilFromDays(days: number): { year: number; month: number; day: number } {
  const z = days + 719468;
  const era = Math.floor(z / 146097);
  const doe = z - era * 146097;
  const yoe = Math.floor(
    (doe - Math.floor(doe / 1460) + Math.floor(doe / 36524) - Math.floor(doe / 146096)) / 365,
  );
  const doy = doe - (365 * yoe + Math.floor(yoe / 4) - Math.floor(yoe / 100));
  const mp = Math.floor((5 * doy + 2) / 153);
  const day = doy - Math.floor((153 * mp + 2) / 5) + 1;
  const month = mp < 10 ? mp + 3 : mp - 9;
  return { year: yoe + era * 400 + (month <= 2 ? 1 : 0), month, day };
}

/** 0 = Sunday … 6 = Saturday. 1970-01-01 was a Thursday. */
export function weekdayOfDays(days: number): number {
  return (((days + 4) % 7) + 7) % 7;
}

/** Days since epoch of the last Sunday of a month. */
function lastSunday(year: number, month: number): number {
  const lastDay =
    daysFromCivil(month === 12 ? year + 1 : year, month === 12 ? 1 : month + 1, 1) - 1;
  return lastDay - weekdayOfDays(lastDay);
}

/** UTC offset of Europe/Amsterdam at `epoch`, in seconds (3600 or 7200). */
export function amsterdamOffsetS(epoch: Epoch): number {
  const { year } = civilFromDays(Math.floor(epoch / DAY_S));
  const start = lastSunday(year, 3) * DAY_S + 3600;
  const end = lastSunday(year, 10) * DAY_S + 3600;
  return epoch >= start && epoch < end ? 7200 : 3600;
}

export interface LocalTime {
  readonly year: number;
  readonly month: number;
  readonly day: number;
  /** 0 = Sunday … 6 = Saturday. */
  readonly weekday: number;
  /** Seconds since local midnight. */
  readonly secondOfDay: number;
}

export function amsterdamLocal(epoch: Epoch): LocalTime {
  const local = epoch + amsterdamOffsetS(epoch);
  const days = Math.floor(local / DAY_S);
  return {
    ...civilFromDays(days),
    weekday: weekdayOfDays(days),
    secondOfDay: local - days * DAY_S,
  };
}

/** 'HH:MM' in Europe/Amsterdam, for messages. */
export function formatLocalTime(epoch: Epoch): string {
  const s = amsterdamLocal(epoch).secondOfDay;
  const hh = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
}

export type TimeBucket = 'weekday-peak' | 'weekday-offpeak' | 'weekend';

const PEAKS: readonly (readonly [number, number])[] = [
  [6 * 3600 + 30 * 60, 9 * 3600],
  [16 * 3600, 18 * 3600 + 30 * 60],
];

/**
 * The time-of-day bucket of docs/risk-model.md: Mon–Fri 06:30–09:00 and 16:00–18:30 are peak,
 * other weekday times off-peak, Saturday and Sunday weekend. Public holidays count as their
 * weekday (v1).
 */
export function timeBucket(epoch: Epoch): TimeBucket {
  const t = amsterdamLocal(epoch);
  if (t.weekday === 0 || t.weekday === 6) {
    return 'weekend';
  }
  return PEAKS.some(([from, to]) => t.secondOfDay >= from && t.secondOfDay < to)
    ? 'weekday-peak'
    : 'weekday-offpeak';
}

/** Seconds of the local day at which a weekday's bucket may change (then midnight). */
const WEEKDAY_MARKS: readonly number[] = [
  6 * 3600 + 30 * 60,
  9 * 3600,
  16 * 3600,
  18 * 3600 + 30 * 60,
  DAY_S,
];

/**
 * The next moment after `epoch` at which `timeBucket` may change: a weekday's peak edges, or
 * the next local midnight. Between `epoch` and this moment the bucket is constant. (A mark where
 * the bucket happens not to change, e.g. Tuesday midnight, is harmless for callers that only
 * use marks to look ahead.)
 */
export function nextBucketMark(epoch: Epoch): Epoch {
  const t = amsterdamLocal(epoch);
  const weekend = t.weekday === 0 || t.weekday === 6;
  const mark = (weekend ? [DAY_S] : WEEKDAY_MARKS).find((m) => m > t.secondOfDay) as number;
  const guess = epoch + (mark - t.secondOfDay);
  // Across a DST switch the local clock jumps: correct by the change in offset.
  return guess - (amsterdamOffsetS(guess) - amsterdamOffsetS(epoch));
}
