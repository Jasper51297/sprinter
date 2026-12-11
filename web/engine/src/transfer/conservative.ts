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
import type { Mode } from '@sprinter/contracts';
import type {
  CalibrationState,
  Complex,
  Platform,
  TimetableSnapshot,
  TransferContext,
  TransferEstimate,
} from '../contracts.ts';
import { defaultChangeS, describeDefaultChange, tripMode, tripModesOf } from './modes.ts';
import type { PathCatalog, SelectedPath } from './paths.ts';
import { calibrationFor, sigmaS, type FastTransferModel } from './personal.ts';
import { describeRule, type ChangeRuleIndex } from './rules.ts';

export function createConservativeModel(
  snapshot: TimetableSnapshot,
  catalog: PathCatalog,
  rules: ChangeRuleIndex,
  calibration?: CalibrationState,
): FastTransferModel {
  /** The decision without words (hot path): seconds, or null when not allowed. */
  const tripModes = tripModesOf(snapshot);
  const modeOf = (trip: number, platform: number): Mode =>
    tripModes[trip] ?? (snapshot.platforms[platform] as Platform).mode;
  const seconds = (ctx: TransferContext): number | null => {
    const from = snapshot.platforms[ctx.fromPlatformIdx];
    const to = snapshot.platforms[ctx.toPlatformIdx];
    if (from === undefined || to === undefined || from.complexIdx !== to.complexIdx) {
      return null;
    }
    const outcome = rules.lookup(
      ctx.fromPlatformIdx,
      ctx.toPlatformIdx,
      ctx.inboundTripIdx,
      ctx.onwardTripIdx,
    );
    if (outcome.kind !== 'none') {
      return outcome.kind === 'forbidden' ? null : outcome.seconds;
    }
    return defaultChangeS(
      snapshot.modes,
      snapshot.complexes[from.complexIdx] as Complex,
      modeOf(ctx.inboundTripIdx, ctx.fromPlatformIdx),
      modeOf(ctx.onwardTripIdx, ctx.toPlatformIdx),
    );
  };

  /** The same decision with its explanation (for estimates shown to people). */
  const decide = (ctx: TransferContext) => {
    const s = seconds(ctx);
    if (s === null) {
      return null;
    }
    const selected = catalog.select(
      ctx.fromPlatformIdx,
      ctx.toPlatformIdx,
      ctx.profile,
    ) as SelectedPath;
    const outcome = rules.lookup(
      ctx.fromPlatformIdx,
      ctx.toPlatformIdx,
      ctx.inboundTripIdx,
      ctx.onwardTripIdx,
    );
    const why =
      outcome.kind === 'seconds'
        ? describeRule(outcome.rule, outcome.seconds)
        : describeDefaultChange(
            snapshot.modes,
            snapshot.complexes[selected.pair.complexIdx] as Complex,
            tripMode(snapshot, ctx.inboundTripIdx, ctx.fromPlatformIdx),
            tripMode(snapshot, ctx.onwardTripIdx, ctx.toPlatformIdx),
          );
    return { selected, seconds: s, why };
  };

  return {
    kind: 'conservative',
    neededSeconds: seconds,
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
