/**
 * The conservative model (pass 1 and every fallback): the change time NS-style rules require.
 *
 * 1. Official change rules for this platform pair, most specific first (rules.ts).
 * 2. rail → rail: the complex's NS standard change time when known, else ModeConfig rail.
 * 3. Same other mode: that mode's conservative time; across modes: cross_mode_change_s.
 *
 * NS change times already include boarding, so no door lead is added: the whole value is
 * reported as `breakdown.reserve`. The path reported is the physical path the personal model
 * would use (for display and for the risk model's geometry check); it does not change `seconds`.
 */
import type {
  CalibrationState,
  Complex,
  TimetableSnapshot,
  TransferContext,
  TransferEstimate,
} from '../contracts.ts';
import { defaultChangeS, tripMode } from './modes.ts';
import type { PathCatalog, SelectedPath } from './paths.ts';
import { calibrationFor, sigmaS, type FastTransferModel } from './personal.ts';
import { describeRule, type ChangeRuleIndex } from './rules.ts';

export function createConservativeModel(
  snapshot: TimetableSnapshot,
  catalog: PathCatalog,
  rules: ChangeRuleIndex,
  calibration?: CalibrationState,
): FastTransferModel {
  const decide = (ctx: TransferContext) => {
    const selected = catalog.select(ctx.fromPlatformIdx, ctx.toPlatformIdx, ctx.profile);
    if (selected === null) {
      return null;
    }
    const outcome = rules.lookup(
      ctx.fromPlatformIdx,
      ctx.toPlatformIdx,
      ctx.inboundTripIdx,
      ctx.onwardTripIdx,
    );
    if (outcome.kind === 'forbidden') {
      return null;
    }
    if (outcome.kind === 'seconds') {
      return {
        selected,
        seconds: outcome.seconds,
        why: describeRule(outcome.rule, outcome.seconds),
      };
    }
    const fallback = defaultChangeS(
      snapshot.modes,
      snapshot.complexes[selected.pair.complexIdx] as Complex,
      tripMode(snapshot, ctx.inboundTripIdx, ctx.fromPlatformIdx),
      tripMode(snapshot, ctx.onwardTripIdx, ctx.toPlatformIdx),
    );
    return { selected, ...fallback };
  };

  return {
    kind: 'conservative',
    neededSeconds: (ctx) => decide(ctx)?.seconds ?? null,
    estimate(ctx: TransferContext): TransferEstimate | null {
      const d = decide(ctx);
      return d === null
        ? null
        : conservativeEstimate(
            d.selected,
            d.seconds,
            d.why,
            sigmaS(d.selected, calibrationFor(snapshot, calibration, ctx)),
          );
    },
  };
}

function conservativeEstimate(
  selected: SelectedPath,
  seconds: number,
  why: string,
  sigma: number,
): TransferEstimate {
  return {
    seconds,
    sigmaS: sigma,
    breakdown: {
      alight: 0,
      onPlatform: 0,
      horizontal: 0,
      vertical: 0,
      gates: 0,
      doorLead: 0,
      reserve: seconds,
      calibration: 0,
    },
    path: selected.path,
    geometry: selected.path.geometry,
    assumptions: [why],
    safetyFlags: selected.path.safety_flags,
  };
}
