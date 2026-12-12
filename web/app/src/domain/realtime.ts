/**
 * Plain-language status of the server's realtime overlay: in the header next to the data ages,
 * and on the results (did this search include delays?). Honesty (CLAUDE.md rule 8): a search on
 * planned times always says so, and why.
 *
 * Ages come from the server (`ageS`, measured on its clock when it answered) plus the time the
 * phone has waited since, so a phone clock that is off does not change them.
 */
import type { PlannedReason, RealtimeStatus, Seconds } from '../engine/api.ts';
import { formatAge } from './time.ts';

/** Why there are no live delays, in a few words (shown in brackets). */
export const PLANNED_REASON_TEXT: Readonly<Record<PlannedReason, string>> = {
  unavailable: 'live data unavailable',
  mismatch: 'live data is for another timetable',
  stale: 'live data too old',
};

/** 'Planned times only (live data unavailable)'. */
export function plannedText(reason: PlannedReason): string {
  const why = PLANNED_REASON_TEXT[reason] as string | undefined;
  return why === undefined ? 'Planned times only' : `Planned times only (${why})`;
}

/** '40 s old' under a minute (the 60 s freshness limit matters), else '3 min old'. */
export function formatLiveAge(ageS: Seconds): string {
  const s = Math.max(0, Math.round(ageS));
  return s < 60 ? `${s} s old` : formatAge(s);
}

function notRefreshedText(status: RealtimeStatus): string | null {
  if (status.kind !== 'live' || status.notRefreshed === null) {
    return null;
  }
  return (PLANNED_REASON_TEXT[status.notRefreshed] as string | undefined) ?? 'unknown';
}

/**
 * Header text for the live data the server had when it last answered, `elapsedS` seconds ago
 * (the age keeps growing until the next answer).
 */
export function realtimeHeaderText(status: RealtimeStatus, elapsedS: Seconds): string {
  if (status.kind === 'planned') {
    return plannedText(status.reason);
  }
  const age = formatLiveAge(status.ageS + Math.max(0, elapsedS));
  const stale = notRefreshedText(status);
  return stale === null ? `Live: ${age}` : `Live: ${age}, not refreshed (${stale})`;
}

/** Results text: whether this search applied delays, cancellations and platform changes. */
export function realtimeResultText(status: RealtimeStatus): string {
  if (status.kind === 'planned') {
    return `${plannedText(status.reason)}: delays, cancellations and platform changes are not included.`;
  }
  const stale = notRefreshedText(status);
  const refreshed = stale === null ? '' : ` The server could not refresh it (${stale}).`;
  return (
    'Live delays applied: times include delays, cancellations and platform changes known ' +
    `to your server when you searched (live data ${formatLiveAge(status.ageS)}).${refreshed}`
  );
}
