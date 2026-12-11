/**
 * Risk: the chance of making a transfer (docs/risk-model.md, decisions R1–R4 and M4).
 *
 * Order of evaluation:
 * 1. No delay model, or a metro inbound trip → unknown (`no-delay-history`).
 * 2. Heuristic geometry and no logged outcome for the pair → unknown (`heuristic-geometry`).
 *    A path that needs a lift → unknown (`lift-required`, decision M4).
 * 3. Otherwise pMake = P(D + E ≤ slack), D the inbound delay in whole minutes from the most
 *    specific histogram (a 60 s bin is a point mass at its lower edge, a wider bin an even
 *    spread over its whole minutes), E ~ N(0, σ_model² + 300 s²); the 300 s² is the ±30 s
 *    rounding of published minutes, the one place where rounding enters.
 *    Live mode (realtime covering the inbound arrival here, at most 60 s old): the realtime
 *    delay is a point value already inside `slackS`, and the residual σ is 30 s, so
 *    pMake = Φ(slack / √(σ_model² + 30²)). Older realtime falls back to history.
 * Unknown is `pMake: null`, never a guess. Drivers are listed most important first.
 */
import type { DelayModel } from '@sprinter/contracts';
import type {
  CalibrationState,
  Complex,
  Risk,
  RiskBand,
  RiskDriver,
  RiskInput,
  RiskModel,
  TimetableSnapshot,
} from '../contracts.ts';
import { timeBucket } from '../time/amsterdam.ts';
import { ChangeRuleIndex, pairOutcomes } from '../transfer/index.ts';
import { DelayIndex, seriesOf, type DelayKey } from './delay.ts';
import { normalCdf } from './normal.ts';

export { DelayIndex, MIN_SAMPLES, seriesOf } from './delay.ts';
export { erfc, normalCdf } from './normal.ts';

/** Variance of the uniform ±30 s rounding of published minute times, s². */
export const ROUNDING_VARIANCE_S2 = 300;
/** Residual σ of a realtime delay (live mode), s. */
export const LIVE_RESIDUAL_SIGMA_S = 30;
/** `platform-change-likely` from this share of arrivals on another platform. */
export const PLATFORM_CHANGE_LIKELY = 0.15;
/** Realtime older than this is not trusted as "known" and is flagged `realtime-stale` (M9). */
export const REALTIME_STALE_S = 60;

export function bandOf(pMake: number): Exclude<RiskBand, 'unknown'> {
  return pMake >= 0.9 ? 'high' : pMake >= 0.7 ? 'medium' : 'low';
}

export function createRiskModel(
  snapshot: TimetableSnapshot,
  delayModel?: DelayModel,
  calibration?: CalibrationState,
): RiskModel {
  const delays = delayModel === undefined ? null : new DelayIndex(delayModel);
  const rules = new ChangeRuleIndex(snapshot);

  /** Drivers that describe the situation, whatever the probability. */
  const contextDrivers = (input: RiskInput, key: DelayKey): RiskDriver[] => {
    const drivers: RiskDriver[] = [];
    const pChange = delays?.platformChange(key) ?? null;
    if (pChange !== null && pChange >= PLATFORM_CHANGE_LIKELY) {
      drivers.push({
        kind: 'platform-change-likely',
        detail: `${Math.round(pChange * 100)}% of arrivals here use another platform than planned`,
      });
    }
    if (input.live === undefined || input.platformConfirmed === false) {
      drivers.push({
        kind: 'platform-not-confirmed',
        detail: 'platforms not yet confirmed by realtime data',
      });
    }
    if (input.live !== undefined && input.live.ageS > REALTIME_STALE_S) {
      drivers.push({
        kind: 'realtime-stale',
        detail: `realtime data is ${Math.round(input.live.ageS)} s old`,
      });
    }
    if (input.fromPlatformIdx !== undefined && input.toPlatformIdx !== undefined) {
      const rule = rules.lookup(
        input.fromPlatformIdx,
        input.toPlatformIdx,
        input.inboundTripIdx,
        input.onwardTripIdx,
      );
      if (rule.kind === 'forbidden') {
        drivers.push({
          kind: 'official-change-not-allowed',
          detail: 'NS rules do not allow this change (change rule type 3)',
        });
      } else if (rule.kind === 'seconds' && rule.rule.transferType === 1) {
        drivers.push({
          kind: 'onward-may-wait',
          detail: 'official timed connection: the onward train may wait',
        });
      }
    }
    return drivers;
  };

  const loggedOutcomes = (input: RiskInput): number =>
    calibration === undefined ||
    input.fromPlatformIdx === undefined ||
    input.toPlatformIdx === undefined
      ? 0
      : pairOutcomes(snapshot, calibration, input.fromPlatformIdx, input.toPlatformIdx);

  return {
    assess(input: RiskInput): Risk {
      const trip = snapshot.trips[input.inboundTripIdx];
      const inboundMode = trip === undefined ? null : snapshot.routes[trip.routeIdx]?.mode;
      const complex = snapshot.complexes[input.complexIdx] as Complex | undefined;
      const key: DelayKey = {
        series: seriesOf(trip?.trainNumber ?? null),
        station: complex?.iffCode?.toLowerCase() ?? null,
        bucket: timeBucket(input.at),
      };
      const context = contextDrivers(input, key);

      const unknown: RiskDriver[] = [];
      if (delays === null) {
        unknown.push({ kind: 'no-delay-history', detail: 'no delay model loaded' });
      } else if (inboundMode === 'metro') {
        unknown.push({ kind: 'no-delay-history', detail: 'no delay history for metro yet' });
      }
      if (input.needed.geometry === 'heuristic' && loggedOutcomes(input) === 0) {
        unknown.push({
          kind: 'heuristic-geometry',
          detail: 'estimated station geometry and no logged outcomes for this platform pair',
        });
      }
      if (input.needed.path.lifts > 0) {
        unknown.push({
          kind: 'lift-required',
          detail: 'the only path needs a lift; lift waits are not modelled',
        });
      }
      const entry = delays?.select(key) ?? null;
      if (unknown.length === 0 && entry === null) {
        unknown.push({
          kind: 'no-delay-history',
          detail: 'no usable delay history for this train and station',
        });
      }
      if (unknown.length > 0 || delays === null || entry === null) {
        return { pMake: null, band: 'unknown', drivers: [...unknown, ...context] };
      }

      const modelDriver: RiskDriver = {
        kind: 'model-uncertainty',
        detail: `transfer time ± ${Math.round(input.needed.sigmaS)} s (${input.needed.geometry} geometry)`,
      };
      if (input.live !== undefined && input.live.ageS <= REALTIME_STALE_S) {
        const sigma = Math.sqrt(input.needed.sigmaS ** 2 + LIVE_RESIDUAL_SIGMA_S ** 2);
        const pMake = normalCdf(input.slackS / sigma);
        const delayDriver: RiskDriver[] =
          input.live.inboundDelayS > 0
            ? [
                {
                  kind: 'inbound-delay',
                  detail: `inbound running ${Math.round(input.live.inboundDelayS)} s late (realtime)`,
                },
              ]
            : [];
        return { pMake, band: bandOf(pMake), drivers: [...delayDriver, modelDriver, ...context] };
      }
      const varianceE = input.needed.sigmaS ** 2 + ROUNDING_VARIANCE_S2;
      const pMake = delays.pMake(entry, input.slackS, Math.sqrt(varianceE));
      const delayDriver: RiskDriver = {
        kind: 'inbound-delay',
        detail: `inbound arrival delay (history: ${entry.level.replaceAll('_', ' ')}, n = ${entry.n})`,
      };
      const primary =
        delays.delayVariance(entry) >= varianceE
          ? [delayDriver, modelDriver]
          : [modelDriver, delayDriver];
      return { pMake, band: bandOf(pMake), drivers: [...primary, ...context] };
    },
  };
}
