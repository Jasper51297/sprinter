/**
 * Which days the timetable on your server covers (the snapshot's service dates, decided by the
 * server's SPRINTER_SNAPSHOT_DAYS). A search outside them would quietly find nothing, so the
 * search screen shows the range and refuses a departure outside it.
 */
import type { Epoch } from '../engine/api.ts';
import { amsterdamDate, formatServiceDate } from './time.ts';

export interface Coverage {
  /** 'Mon 14 Dec – Fri 18 Dec' ('ma 14 dec – vr 18 dec'), in the active language. */
  readonly label: string;
  /** Bounds for `<input type="datetime-local">` (Amsterdam time). */
  readonly min: string;
  readonly max: string;
}

function inputDate(serviceDate: string): string {
  return `${serviceDate.slice(0, 4)}-${serviceDate.slice(4, 6)}-${serviceDate.slice(6, 8)}`;
}

/** The covered range, or null when the server reports no service dates (it has no timetable). */
export function timetableCoverage(serviceDates: readonly string[]): Coverage | null {
  const sorted = [...serviceDates].sort();
  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  if (first === undefined || last === undefined) {
    return null;
  }
  const label =
    first === last
      ? formatServiceDate(first)
      : `${formatServiceDate(first)} – ${formatServiceDate(last)}`;
  return { label, min: `${inputDate(first)}T00:00`, max: `${inputDate(last)}T23:59` };
}

/** True when a departure falls on a covered day (Amsterdam calendar), or no dates are known. */
export function isCovered(serviceDates: readonly string[], departAfter: Epoch): boolean {
  return serviceDates.length === 0 || serviceDates.includes(amsterdamDate(departAfter));
}
