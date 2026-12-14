/**
 * Time helpers. Everything inside Sprinter is UTC epoch seconds; Europe/Amsterdam exists only
 * for display and for turning what you type ("leave at 14:30") into an epoch (CLAUDE.md rule 1).
 */
import type { Epoch, Seconds } from '../engine/api.ts';

export const TIME_ZONE = 'Europe/Amsterdam';

const partsFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

export interface LocalParts {
  readonly year: number;
  readonly month: number;
  readonly day: number;
  readonly hour: number;
  readonly minute: number;
  readonly second: number;
}

/** Wall-clock parts in Amsterdam for an epoch. */
export function amsterdamParts(epoch: Epoch): LocalParts {
  const parts: Record<string, number> = {};
  for (const p of partsFormat.formatToParts(new Date(epoch * 1000))) {
    if (p.type !== 'literal') {
      parts[p.type] = Number(p.value);
    }
  }
  const get = (key: string): number => parts[key] ?? 0;
  return {
    year: get('year'),
    month: get('month'),
    day: get('day'),
    hour: get('hour'),
    minute: get('minute'),
    second: get('second'),
  };
}

/** Seconds to add to UTC to get Amsterdam wall-clock time (3600 in winter, 7200 in summer). */
export function amsterdamOffsetS(epoch: Epoch): Seconds {
  const p = amsterdamParts(epoch);
  const asUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
  return asUtc - epoch;
}

/** Epoch for an Amsterdam wall-clock time. Two passes handle the DST change correctly. */
export function amsterdamToEpoch(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
): Epoch {
  const naive = Date.UTC(year, month - 1, day, hour, minute) / 1000;
  const first = naive - amsterdamOffsetS(naive);
  return naive - amsterdamOffsetS(first);
}

/** Parse the value of an `<input type="datetime-local">` ("2026-12-11T14:30") as Amsterdam time. */
export function parseLocalDateTime(value: string): Epoch | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value);
  if (m === null) {
    return null;
  }
  return amsterdamToEpoch(Number(m[1]), Number(m[2]), Number(m[3]), Number(m[4]), Number(m[5]));
}

/** The value for an `<input type="datetime-local">` showing this epoch in Amsterdam time. */
export function toLocalDateTimeValue(epoch: Epoch): string {
  const p = amsterdamParts(epoch);
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}`;
}

/** 'YYYYMMDD' of the Amsterdam calendar date. */
export function amsterdamDate(epoch: Epoch): string {
  const p = amsterdamParts(epoch);
  return `${p.year}${pad(p.month)}${pad(p.day)}`;
}

/** 'HH:MM' in Amsterdam time. */
export function formatClock(epoch: Epoch): string {
  const p = amsterdamParts(epoch);
  return `${pad(p.hour)}:${pad(p.minute)}`;
}

/** '11 Dec 14:30' in Amsterdam time. */
export function formatDateTime(epoch: Epoch): string {
  const p = amsterdamParts(epoch);
  return `${p.day} ${MONTHS[p.month - 1] ?? ''} ${pad(p.hour)}:${pad(p.minute)}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** '11 Dec 2026': the Amsterdam calendar date. */
export function formatDay(epoch: Epoch): string {
  const p = amsterdamParts(epoch);
  return `${p.day} ${MONTHS[p.month - 1] ?? ''} ${p.year}`;
}

/** A duration for people: '45 s', '9 min', '1 h 05 min'. Rounds to whole minutes from 1 min. */
export function formatDuration(seconds: Seconds): string {
  const sign = seconds < 0 ? '−' : '';
  const s = Math.abs(Math.round(seconds));
  if (s < 60) {
    return `${sign}${s} s`;
  }
  const minutes = Math.round(s / 60);
  if (minutes < 60) {
    return `${sign}${minutes} min`;
  }
  return `${sign}${Math.floor(minutes / 60)} h ${pad(minutes % 60)} min`;
}

/** Seconds with an explicit sign: '+34 s', '−6 s'. */
export function formatSignedSeconds(seconds: Seconds): string {
  const s = Math.round(seconds);
  return `${s < 0 ? '−' : '+'}${Math.abs(s)} s`;
}

/** Minutes with an explicit sign: '+9 min', '−22 min', '0 min'. */
export function formatSignedMinutes(seconds: Seconds): string {
  const m = Math.round(seconds / 60);
  if (m === 0) {
    return '0 min';
  }
  return `${m < 0 ? '−' : '+'}${Math.abs(m)} min`;
}

/** A countdown 'm:ss' (or '−m:ss' once passed). */
export function formatCountdown(seconds: Seconds): string {
  const sign = seconds < 0 ? '−' : '';
  const s = Math.abs(Math.floor(seconds));
  return `${sign}${Math.floor(s / 60)}:${pad(s % 60)}`;
}

/** How old something is: 'just now', '5 min old', '3 h old', '2 days old'. */
export function formatAge(ageS: Seconds): string {
  if (ageS < 60) {
    return 'just now';
  }
  if (ageS < 3600) {
    return `${Math.floor(ageS / 60)} min old`;
  }
  if (ageS < 2 * 86400) {
    return `${Math.floor(ageS / 3600)} h old`;
  }
  return `${Math.floor(ageS / 86400)} days old`;
}

/** Current time as epoch seconds. The only place the UI reads the clock. */
export function nowEpoch(): Epoch {
  return Math.floor(Date.now() / 1000);
}

function pad(n: number): string {
  return String(n).padStart(2, '0');
}
