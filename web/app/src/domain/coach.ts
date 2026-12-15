/**
 * Coach advice in words (decision D30): "Ride in coach 3 of 8, counted from the front (front
 * unit)", the door's distance to the path, where the position comes from, and the short form
 * an itinerary shows per change.
 */
import type { CoachAdvice, TransferEstimate } from '@sprinter/contracts';
import { t } from '../i18n/index.ts';

/** 'front unit', 'rear unit', 'unit 2 of 3'; null for a train of one unit or an unknown one. */
function unitText(a: CoachAdvice): string | null {
  if (a.unit === null || a.units <= 1) {
    return null;
  }
  if (a.unit === 1) {
    return t('results.coach.frontUnit');
  }
  if (a.unit === a.units) {
    return t('results.coach.rearUnit');
  }
  return t('results.coach.unit', { unit: a.unit, units: a.units });
}

/** 'Ride in coach 3 of 8, counted from the front (front unit)'. */
export function coachText(a: CoachAdvice): string {
  const unit = unitText(a);
  return unit === null
    ? t('results.coach.ride', { coach: a.coach, coaches: a.coaches })
    : t('results.coach.rideInUnit', { coach: a.coach, coaches: a.coaches, unit });
}

/** 'Its nearest door is 12 m from where your path leaves the platform.' */
export function coachDoorText(a: CoachAdvice): string {
  return t('results.coach.door', {
    metres: t('results.meters', { m: Math.round(a.doorToPathM) }),
  });
}

/** 'Position from NS.' or 'Estimated from the stop boards (OpenStreetMap).' */
export function coachSourceText(a: CoachAdvice): string {
  return a.source === 'ns' ? t('results.coach.sourceNs') : t('results.coach.sourceStopBoards');
}

/** 'coach 3/8', for a change in an itinerary. */
export function coachShortText(a: CoachAdvice): string {
  return t('results.coach.short', { coach: a.coach, coaches: a.coaches });
}

/** The breakdown's note on the walk along the platforms: from which coach, or the best door. */
export function onPlatformNote(estimate: TransferEstimate): string {
  for (const a of estimate.assumptions) {
    if (a.code === 'coach') {
      return t('results.row.onPlatformCoach', {
        coach: a.params.coach,
        coaches: a.params.coaches,
      });
    }
  }
  return t('results.row.onPlatformBestDoor');
}
