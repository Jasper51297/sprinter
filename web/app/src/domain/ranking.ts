/**
 * Ranking of options (decision M3).
 *
 * - Every physically possible option is shown, ranked by expected time saved.
 * - Options whose risk is unknown (no expected saving can be computed) come after all options
 *   with a known risk. Among themselves they are ranked by the time saved if you make it.
 * - A profile may set a confidence floor: options with a *known* chance below it are hidden.
 *   Unknown chances are never "below" anything, so they stay visible.
 *
 * The UI applies this itself, whatever order the engine returns, so the rule holds everywhere.
 */
import type { Itinerary } from '@sprinter/contracts';

export interface RankedOptions {
  readonly ranked: readonly Itinerary[];
  /** How many options the confidence floor hid. */
  readonly hiddenByFloor: number;
}

export function rankAggressive(options: readonly Itinerary[], floor: number | null): RankedOptions {
  const visible = options.filter((it) => {
    const p = it.bet?.pMake ?? null;
    return floor === null || p === null || p >= floor;
  });
  const tieBreak = (a: Itinerary, b: Itinerary): number =>
    (b.savingS ?? 0) - (a.savingS ?? 0) || a.departure - b.departure;
  const known = visible
    .filter((it) => it.bet?.expectedSavingS != null)
    .sort(
      (a, b) => (b.bet?.expectedSavingS ?? 0) - (a.bet?.expectedSavingS ?? 0) || tieBreak(a, b),
    );
  const unknown = visible.filter((it) => it.bet?.expectedSavingS == null).sort(tieBreak);
  return { ranked: [...known, ...unknown], hiddenByFloor: options.length - visible.length };
}

/** Baseline options in departure order. */
export function sortBaseline(options: readonly Itinerary[]): Itinerary[] {
  return [...options].sort((a, b) => a.departure - b.departure || a.arrival - b.arrival);
}
