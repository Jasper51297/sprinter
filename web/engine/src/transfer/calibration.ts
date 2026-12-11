/**
 * Calibration look-ups (CalibrationState lives on the phone; the engine only reads it).
 *
 * - `alpha` multiplies movement time per profile (1 = model as-is).
 * - `betaS` is an additive correction per `complexId|fromPlatformId|toPlatformId|timeBucket`,
 *   where the bucket is the risk model's time-of-day bucket of the inbound arrival.
 */
import type { CalibrationState, Epoch, ProfileId, TimetableSnapshot } from '../contracts.ts';
import { timeBucket, type TimeBucket } from '../time/amsterdam.ts';

export interface PairCalibration {
  readonly alpha: number;
  readonly betaS: number;
  /** Logged outcomes behind betaS (0 = none). */
  readonly n: number;
}

export const NO_CALIBRATION: PairCalibration = { alpha: 1, betaS: 0, n: 0 };

const BUCKETS: readonly TimeBucket[] = ['weekday-peak', 'weekday-offpeak', 'weekend'];

/** `complexId|fromPlatformId|toPlatformId|` (append the bucket). */
export function pairKeyPrefix(snapshot: TimetableSnapshot, fromIdx: number, toIdx: number): string {
  const from = snapshot.platforms[fromIdx] as { id: string; complexIdx: number };
  const to = snapshot.platforms[toIdx] as { id: string };
  const complex = snapshot.complexes[from.complexIdx] as { id: string };
  return `${complex.id}|${from.id}|${to.id}|`;
}

export function pairCalibration(
  snapshot: TimetableSnapshot,
  calibration: CalibrationState,
  profileId: ProfileId,
  fromIdx: number,
  toIdx: number,
  at: Epoch,
): PairCalibration {
  const personal = calibration.personal[profileId] as { alpha: number } | undefined;
  const pair = calibration.pairs[pairKeyPrefix(snapshot, fromIdx, toIdx) + timeBucket(at)];
  return {
    alpha: personal === undefined ? 1 : personal.alpha,
    betaS: pair === undefined ? 0 : pair.betaS,
    n: pair === undefined ? 0 : pair.n,
  };
}

/** Logged outcomes for a platform pair over all time buckets (risk rule R3). */
export function pairOutcomes(
  snapshot: TimetableSnapshot,
  calibration: CalibrationState,
  fromIdx: number,
  toIdx: number,
): number {
  const prefix = pairKeyPrefix(snapshot, fromIdx, toIdx);
  return BUCKETS.reduce((sum, bucket) => sum + (calibration.pairs[prefix + bucket]?.n ?? 0), 0);
}

/**
 * Platform pairs (`from × platformCount + to`) with a calibration entry in some time bucket:
 * only for these does the walking time depend on the time of day.
 */
export function calibratedPairs(
  snapshot: TimetableSnapshot,
  calibration: CalibrationState,
): ReadonlySet<number> {
  const byId = new Map(snapshot.platforms.map((p, i) => [p.id, i]));
  const pairs = new Set<number>();
  for (const key of Object.keys(calibration.pairs)) {
    const [, fromId, toId] = key.split('|');
    const from = byId.get(fromId as string);
    const to = byId.get(toId as string);
    if (from !== undefined && to !== undefined) {
      pairs.add(from * snapshot.platforms.length + to);
    }
  }
  return pairs;
}
