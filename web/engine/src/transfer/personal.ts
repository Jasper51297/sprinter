/**
 * The personal transfer model (pass 2), docs/transfer-model.md:
 *
 *   t_needed = alight + movement' + gates + doorLead + reserve
 *   movement  = onPlatform + path            (walking on the platforms, the fastest path)
 *   movement' = max(0, α × movement + β)     (calibration; zero correction without it)
 *
 * - onPlatform = on-platform metres (artefact default, or 20 m) / flat pace ("best door", v1)
 * - path       = the fastest candidate path for this profile (paths.ts)
 * - gates      = 10 s between rail and metro (decision M7)
 * - doorLead   = the operator's door-close lead for the ONWARD trip's mode when the profile
 *                respects it (`respectDoorCloseLead`, off by default: decision M11), else 0
 * Calibration only rescales the movement and never makes it negative: alight, gates, door lead
 * and reserve are never reduced, so with the lead on, nothing plans boarding after the whistle.
 */
import type { Mode } from '@sprinter/contracts';
import type {
  CalibrationState,
  Platform,
  TimetableSnapshot,
  TransferContext,
  TransferEstimate,
  TransferModel,
} from '../contracts.ts';
import {
  BEST_DOOR_ASSUMPTION,
  CALIBRATION_SHRINK_N,
  GATES_ASSUMPTION,
  HEURISTIC_ASSUMPTION,
  LIFT_ASSUMPTION,
  SIGMA_BY_GEOMETRY_S,
} from './constants.ts';
import { NO_CALIBRATION, pairCalibration, type PairCalibration } from './calibration.ts';
import { doorLeadS, gatesS, tripModesOf } from './modes.ts';
import type { PathCatalog, SelectedPath } from './paths.ts';

/** A transfer model that can also answer "how many seconds" cheaply (the search's hot path). */
export interface FastTransferModel extends TransferModel {
  /** Equal to `estimate(ctx)?.seconds ?? null`, without building the breakdown. */
  neededSeconds(ctx: TransferContext): number | null;
}

/** The personal model also knows which flat pace would use up exactly the available time. */
export interface PersonalTransferModel extends FastTransferModel {
  requiredPaceMps(ctx: TransferContext, availableS: number): number | null;
}

/** σ of an estimate: by geometry source, shrinking with logged outcomes for the pair. */
export function sigmaS(selected: SelectedPath, calibration: PairCalibration): number {
  return (
    SIGMA_BY_GEOMETRY_S[selected.path.geometry] /
    Math.sqrt(1 + calibration.n / CALIBRATION_SHRINK_N)
  );
}

export function calibrationFor(
  snapshot: TimetableSnapshot,
  calibration: CalibrationState | undefined,
  ctx: TransferContext,
): PairCalibration {
  return calibration === undefined
    ? NO_CALIBRATION
    : pairCalibration(
        snapshot,
        calibration,
        ctx.profile.id,
        ctx.fromPlatformIdx,
        ctx.toPlatformIdx,
        ctx.at,
      );
}

export function createPersonalModel(
  snapshot: TimetableSnapshot,
  catalog: PathCatalog,
  calibration?: CalibrationState,
): PersonalTransferModel {
  const tripModes = tripModesOf(snapshot);
  const modeOf = (trip: number, platform: number): Mode =>
    tripModes[trip] ?? (snapshot.platforms[platform] as Platform).mode;
  /** The operator's door-close lead, when the profile respects it (decision M11). */
  const doorLeadOf = (ctx: TransferContext, outMode: Mode): number =>
    ctx.profile.respectDoorCloseLead === true ? doorLeadS(snapshot.modes, outMode) : 0;
  const gatesOf = (ctx: TransferContext, outMode: Mode): number =>
    gatesS(modeOf(ctx.inboundTripIdx, ctx.fromPlatformIdx), outMode);
  /** Movement after calibration: rescaled, never below zero. */
  const calibratedOf = (movement: number, cal: PairCalibration): number =>
    Math.max(0, cal.alpha * movement + cal.betaS);

  const parts = (ctx: TransferContext) => {
    const selected = catalog.select(ctx.fromPlatformIdx, ctx.toPlatformIdx, ctx.profile);
    if (selected === null) {
      return null;
    }
    const cal = calibrationFor(snapshot, calibration, ctx);
    const movement = selected.onPlatformS + selected.horizontalS + selected.verticalS;
    const calibrated = calibratedOf(movement, cal);
    const outMode = modeOf(ctx.onwardTripIdx, ctx.toPlatformIdx);
    const doorLead = doorLeadOf(ctx, outMode);
    const gates = gatesOf(ctx, outMode);
    // Fixed terms: never reduced by calibration (CLAUDE.md rule 7).
    const fixed = ctx.profile.alightS + gates + doorLead + ctx.profile.personalReserveS;
    return {
      selected,
      cal,
      doorLead,
      gates,
      fixed,
      calibrationS: calibrated - movement,
      seconds: fixed + calibrated,
    };
  };

  /** Same number as parts(ctx).seconds, without building anything (the search's hot path). */
  const neededSeconds = (ctx: TransferContext): number | null => {
    const selected = catalog.select(ctx.fromPlatformIdx, ctx.toPlatformIdx, ctx.profile);
    if (selected === null) {
      return null;
    }
    const movement = selected.onPlatformS + selected.horizontalS + selected.verticalS;
    const outMode = modeOf(ctx.onwardTripIdx, ctx.toPlatformIdx);
    return (
      ctx.profile.alightS +
      gatesOf(ctx, outMode) +
      doorLeadOf(ctx, outMode) +
      ctx.profile.personalReserveS +
      (calibration === undefined
        ? movement
        : calibratedOf(movement, calibrationFor(snapshot, calibration, ctx)))
    );
  };

  return {
    kind: 'aggressive',
    neededSeconds,
    requiredPaceMps(ctx: TransferContext, availableS: number): number | null {
      const p = parts(ctx);
      if (p === null) {
        return null;
      }
      // Solve fixed + α × (flatMetres / v + vertical) + β = available for v.
      const flatM = p.selected.pair.onPlatformM + p.selected.path.horizontal_m;
      const budget = availableS - p.fixed;
      const denominator = budget - p.cal.betaS - p.cal.alpha * p.selected.verticalS;
      return flatM > 0 && budget >= 0 && denominator > 0
        ? (p.cal.alpha * flatM) / denominator
        : null;
    },
    estimate(ctx: TransferContext): TransferEstimate | null {
      const p = parts(ctx);
      if (p === null) {
        return null;
      }
      const { selected, cal } = p;
      const assumptions = [BEST_DOOR_ASSUMPTION];
      if (selected.path.geometry === 'heuristic') {
        assumptions.push(HEURISTIC_ASSUMPTION);
      }
      if (selected.path.lifts > 0) {
        assumptions.push(LIFT_ASSUMPTION);
      }
      if (p.gates > 0) {
        assumptions.push(GATES_ASSUMPTION);
      }
      if (cal.alpha !== 1 || cal.n > 0) {
        assumptions.push('corrected with your logged outcomes (calibration)');
      }
      return {
        seconds: p.seconds,
        sigmaS: sigmaS(selected, cal),
        breakdown: {
          alight: ctx.profile.alightS,
          onPlatform: selected.onPlatformS,
          horizontal: selected.horizontalS,
          vertical: selected.verticalS,
          gates: p.gates,
          doorLead: p.doorLead,
          reserve: ctx.profile.personalReserveS,
          calibration: p.calibrationS,
        },
        path: selected.path,
        geometry: selected.path.geometry,
        assumptions,
        safetyFlags: selected.path.safety_flags,
      };
    },
  };
}
