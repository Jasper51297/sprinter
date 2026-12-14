/**
 * Plain-language status of the server's realtime overlay, in the active language: in the header
 * next to the data ages, and on the results (did this search include delays?). Honesty (CLAUDE.md rule 8): a search on
 * planned times always says so, and why.
 *
 * Ages come from the server (`ageS`, measured on its clock when it answered) plus the time the
 * phone has waited since, so a phone clock that is off does not change them.
 */
import type { PlannedReason, RealtimeStatus, Seconds } from '../engine/api.ts';
import { t, type Key } from '../i18n/index.ts';
import { formatAge } from './time.ts';

const PLANNED_REASON_KEY = {
  unavailable: 'results.realtime.unavailable',
  mismatch: 'results.realtime.mismatch',
  stale: 'results.realtime.stale',
} as const satisfies Record<PlannedReason, Key>;

/** Why there are no live delays, in a few words (shown in brackets); null for an unknown reason. */
export function plannedReasonText(reason: PlannedReason): string | null {
  return Object.prototype.hasOwnProperty.call(PLANNED_REASON_KEY, reason)
    ? t(PLANNED_REASON_KEY[reason])
    : null;
}

/** 'Planned times only (live data unavailable)'. */
export function plannedText(reason: PlannedReason): string {
  const why = plannedReasonText(reason);
  return why === null ? t('results.realtime.planned') : t('results.realtime.plannedWhy', { why });
}

/** '40 s old' under a minute (the 60 s freshness limit matters), else '3 min old'. */
export function formatLiveAge(ageS: Seconds): string {
  const s = Math.max(0, Math.round(ageS));
  return s < 60 ? t('time.secondsOld', { n: s }) : formatAge(s);
}

function notRefreshedText(status: RealtimeStatus): string | null {
  if (status.kind !== 'live' || status.notRefreshed === null) {
    return null;
  }
  return plannedReasonText(status.notRefreshed) ?? t('results.realtime.unknownReason');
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
  const why = notRefreshedText(status);
  return why === null
    ? t('results.realtime.header', { age })
    : t('results.realtime.headerNotRefreshed', { age, why });
}

/** Results text: whether this search applied delays, cancellations and platform changes. */
export function realtimeResultText(status: RealtimeStatus): string {
  if (status.kind === 'planned') {
    return t('results.realtime.resultPlanned', { planned: plannedText(status.reason) });
  }
  const age = formatLiveAge(status.ageS);
  const why = notRefreshedText(status);
  return why === null
    ? t('results.realtime.resultLive', { age })
    : t('results.realtime.resultLiveNotRefreshed', { age, why });
}
