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

function specificity(rule: ChangeRule): number {
  return Number(rule.fromTripIdx !== null) + Number(rule.toTripIdx !== null);
}

/** Fold the rules of one specificity level that match `toIdx` and `outTrip` into `best`. */
function fold(
  rules: readonly ChangeRule[] | undefined,
  level: number,
  toIdx: number,
  outTrip: number,
  best: RuleOutcome,
): RuleOutcome {
  let result = best;
  for (const rule of rules ?? []) {
    if (result.kind === 'forbidden') {
      break;
    }
    if (
      rule.toPlatformIdx !== toIdx ||
      specificity(rule) !== level ||
      (rule.toTripIdx !== null && rule.toTripIdx !== outTrip)
    ) {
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
  /** Rules naming the inbound trip, by (inbound trip, from platform): most lookups miss here. */
  private readonly byInbound = new Map<number, ChangeRule[]>();
  /** Rules for any inbound trip, by platform pair (none in the NS data). */
  private readonly byPairAny = new Map<number, ChangeRule[]>();
  /** 1 for trips that some rule names as the inbound trip (skips the map for the others). */
  private readonly named: Uint8Array;
  private readonly platformCount: number;

  constructor(snapshot: TimetableSnapshot) {
    this.platformCount = snapshot.platforms.length;
    this.named = new Uint8Array(snapshot.trips.length);
    for (const rule of snapshot.changeRules) {
      const [map, key] =
        rule.fromTripIdx === null
          ? [this.byPairAny, rule.fromPlatformIdx * this.platformCount + rule.toPlatformIdx]
          : [this.byInbound, rule.fromTripIdx * this.platformCount + rule.fromPlatformIdx];
      if (rule.fromTripIdx !== null) {
        this.named[rule.fromTripIdx] = 1;
      }
      const list = map.get(key);
      if (list === undefined) {
        map.set(key, [rule]);
      } else {
        list.push(rule);
      }
    }
  }

  /** The rule that decides this change. Trip index -1 means "unknown trip" (matches no trip rule). */
  lookup(fromIdx: number, toIdx: number, inTrip: number, outTrip: number): RuleOutcome {
    const named =
      this.named[inTrip] === 1
        ? this.byInbound.get(inTrip * this.platformCount + fromIdx)
        : undefined;
    const anyFrom =
      this.byPairAny.size === 0
        ? undefined
        : this.byPairAny.get(fromIdx * this.platformCount + toIdx);
    if (named === undefined && anyFrom === undefined) {
      return NONE;
    }
    for (let level = 2; level >= 0; level--) {
      const outcome = fold(
        anyFrom,
        level,
        toIdx,
        outTrip,
        fold(named, level, toIdx, outTrip, NONE),
      );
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
