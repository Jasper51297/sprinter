/**
 * Official change rules (GTFS transfers.txt, from NS IFF changes.dat), looked up most specific
 * first: trip + trip, then trip + any / any + trip, then platform pair only.
 *
 * At one level of specificity:
 * - any type 3 → not allowed;
 * - type 0 or 1 that names a trip → allowed whenever available ≥ 0 (0 s needed);
 * - type 2 → its minimum change time;
 * - several rules → the most conservative (largest) time.
 * A rule that carries no time (type 0/1 without a trip, or type 2 without a minimum) is skipped
 * and the search continues at the next level, then at the mode defaults.
 */
import type { ChangeRule, TimetableSnapshot } from '../contracts.ts';

export type RuleOutcome =
  | { readonly kind: 'forbidden'; readonly rule: ChangeRule }
  | { readonly kind: 'seconds'; readonly seconds: number; readonly rule: ChangeRule }
  | { readonly kind: 'none' };

const NONE: RuleOutcome = { kind: 'none' };
/** Inner key for rules without an inbound trip. */
const ANY_TRIP = -1;

function specificity(rule: ChangeRule): number {
  return Number(rule.fromTripIdx !== null) + Number(rule.toTripIdx !== null);
}

/** Fold the rules of one specificity level that match `outTrip` into `best`. */
function fold(
  rules: readonly ChangeRule[] | undefined,
  level: number,
  outTrip: number,
  best: RuleOutcome,
): RuleOutcome {
  let result = best;
  for (const rule of rules ?? []) {
    if (result.kind === 'forbidden') {
      break;
    }
    if (specificity(rule) !== level || (rule.toTripIdx !== null && rule.toTripIdx !== outTrip)) {
      continue;
    }
    if (rule.transferType === 3) {
      result = { kind: 'forbidden', rule };
      continue;
    }
    const seconds = rule.transferType === 2 ? rule.minTransferTimeS : level > 0 ? 0 : null;
    if (seconds !== null && (result.kind === 'none' || seconds > result.seconds)) {
      result = { kind: 'seconds', seconds, rule };
    }
  }
  return result;
}

export class ChangeRuleIndex {
  /** platform pair → inbound trip (or ANY_TRIP) → rules. */
  private readonly byPair = new Map<number, Map<number, ChangeRule[]>>();
  private readonly platformCount: number;

  constructor(snapshot: TimetableSnapshot) {
    this.platformCount = snapshot.platforms.length;
    for (const rule of snapshot.changeRules) {
      const key = rule.fromPlatformIdx * this.platformCount + rule.toPlatformIdx;
      let inner = this.byPair.get(key);
      if (inner === undefined) {
        inner = new Map();
        this.byPair.set(key, inner);
      }
      const tripKey = rule.fromTripIdx ?? ANY_TRIP;
      const list = inner.get(tripKey);
      if (list === undefined) {
        inner.set(tripKey, [rule]);
      } else {
        list.push(rule);
      }
    }
  }

  /** The rule that decides this change. Trip index -1 means "unknown trip" (matches no trip rule). */
  lookup(fromIdx: number, toIdx: number, inTrip: number, outTrip: number): RuleOutcome {
    const inner = this.byPair.get(fromIdx * this.platformCount + toIdx);
    if (inner === undefined) {
      return NONE;
    }
    const named = inTrip === ANY_TRIP ? undefined : inner.get(inTrip);
    const anyFrom = inner.get(ANY_TRIP);
    for (let level = 2; level >= 0; level--) {
      const outcome = fold(anyFrom, level, outTrip, fold(named, level, outTrip, NONE));
      if (outcome.kind !== 'none') {
        return outcome;
      }
    }
    return NONE;
  }
}

/** Human-readable description of the rule that set a conservative change time. */
export function describeRule(rule: ChangeRule, seconds: number): string {
  switch (rule.transferType) {
    case 0:
      return 'official NS-designated connection: allowed whenever the onward train has not left (change rule type 0)';
    case 1:
      return 'official timed connection: the onward train may wait (change rule type 1)';
    default:
      return `official minimum change time: ${seconds} s (change rule type 2)`;
  }
}
