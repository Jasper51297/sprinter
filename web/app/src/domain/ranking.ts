/**
 * Ranking of options (decision M3).
 *
 * - Every option the server returns is shown, ranked by expected time saved.
 * - Options whose risk is unknown (no expected saving can be computed) come after all options
 *   with a known risk. Among themselves they are ranked by the time saved if you make it.
 *
 * The server applies the profile's confidence floor (it leaves out options with a known chance
 * below it) and ranks too; the app ranks again, so the rule holds whatever order arrives.
 */
import type { Itinerary } from '@sprinter/contracts';

export function rankAggressive(options: readonly Itinerary[]): readonly Itinerary[] {
  const tieBreak = (a: Itinerary, b: Itinerary): number =>
    (b.savingS ?? 0) - (a.savingS ?? 0) || a.departure - b.departure;
  const known = options
    .filter((it) => it.bet?.expectedSavingS != null)
    .sort(
      (a, b) => (b.bet?.expectedSavingS ?? 0) - (a.bet?.expectedSavingS ?? 0) || tieBreak(a, b),
    );
  const unknown = options.filter((it) => it.bet?.expectedSavingS == null).sort(tieBreak);
  return [...known, ...unknown];
}

/** Baseline options in departure order. */
export function sortBaseline(options: readonly Itinerary[]): Itinerary[] {
  return [...options].sort((a, b) => a.departure - b.departure || a.arrival - b.arrival);
}
