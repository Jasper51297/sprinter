/**
 * Plain-language status of the realtime overlay: in the header next to the data ages, and on
 * the results (did this search include delays?). Honesty (CLAUDE.md rule 8): a search on
 * planned times always says so, and why.
 */
import type { Epoch, Seconds } from '@sprinter/engine';
import type { PlannedReason, RealtimeStatus } from '../engine/api.ts';
import { formatAge } from './time.ts';

/** Why there are no live delays, in a few words (shown in brackets). */
export const PLANNED_REASON_TEXT: Readonly<Record<PlannedReason, string | null>> = {
  'not-requested': null,
  demo: 'demo data',
  'no-token': 'no device token',
  offline: 'offline',
  timeout: 'live data took too long',
  refused: 'device token refused',
  unavailable: 'live data unavailable',
  mismatch: 'live data is for another timetable',
  stale: 'live data too old',
};

/** 'Planned times only (offline)'. */
export function plannedText(reason: PlannedReason): string {
  const why = PLANNED_REASON_TEXT[reason];
  return why === null ? 'Planned times only' : `Planned times only (${why})`;
}

/** '40 s old' under a minute (the 60 s freshness limit matters), else '3 min old'. */
export function formatLiveAge(ageS: Seconds): string {
  const s = Math.max(0, Math.round(ageS));
  return s < 60 ? `${s} s old` : formatAge(s);
}

/**
 * Header text: the live data the app holds now. `null` = no search has asked for it yet in
 * this session. The age keeps growing until the next search refreshes it.
 */
export function realtimeHeaderText(status: RealtimeStatus | null, now: Epoch): string {
  if (status === null) {
    return 'Live: not checked yet';
  }
  if (status.kind === 'planned') {
    return plannedText(status.reason);
  }
  const age = formatLiveAge(now - status.asOf);
  return status.notRefreshed === null
    ? `Live: ${age}`
    : `Live: ${age}, not refreshed (${PLANNED_REASON_TEXT[status.notRefreshed] ?? 'unknown'})`;
}

/** Results text: whether this search applied delays, cancellations and platform changes. */
export function realtimeResultText(status: RealtimeStatus): string {
  if (status.kind === 'planned') {
    return `${plannedText(status.reason)}: delays, cancellations and platform changes are not included.`;
  }
  const refreshed =
    status.notRefreshed === null
      ? ''
      : ` It could not be refreshed (${PLANNED_REASON_TEXT[status.notRefreshed] ?? 'unknown'}).`;
  return (
    'Live delays applied: times include delays, cancellations and platform changes known ' +
    `when you searched (live data ${formatLiveAge(status.ageS)}).${refreshed}`
  );
}
