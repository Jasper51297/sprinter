/**
 * The personal transfer model (pass 2), docs/transfer-model.md:
 *
 *   t_needed = alight + onPlatform + path + doorLead + reserve + calibration
 *
 * - onPlatform = on-platform metres (artefact default, or 20 m) / flat pace ("best door", v1)
 * - path       = the fastest candidate path for this profile (paths.ts)
 * - doorLead   = the operator's door-close lead for the ONWARD trip's mode; no profile reduces it
 * - calibration = (α − 1) × (onPlatform + path) + β(pair, bucket); zero without calibration
 */
import type {
  CalibrationState,
  TimetableSnapshot,
  TransferContext,
  TransferEstimate,
  TransferModel,
} from '../contracts.ts';
import {
  BEST_DOOR_ASSUMPTION,
  CALIBRATION_SHRINK_N,
  HEURISTIC_ASSUMPTION,
  LIFT_ASSUMPTION,
  SIGMA_BY_GEOMETRY_S,
} from './constants.ts';
import { NO_CALIBRATION, pairCalibration, type PairCalibration } from './calibration.ts';
import { doorLeadS, tripMode } from './modes.ts';
import type { PathCatalog, SelectedPath } from './paths.ts';

/** A transfer model that can also answer "how many seconds" cheaply (the search's hot path). */
export interface FastTransferModel extends TransferModel {
  /** Equal to `estimate(ctx)?.seconds ?? null`, without building the breakdown. */
  neededSeconds(ctx: TransferContext): number | null;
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
): FastTransferModel {
  const parts = (ctx: TransferContext) => {
    const selected = catalog.select(ctx.fromPlatformIdx, ctx.toPlatformIdx, ctx.profile);
    if (selected === null) {
      return null;
    }
    const cal = calibrationFor(snapshot, calibration, ctx);
    const movement = selected.onPlatformS + selected.horizontalS + selected.verticalS;
    const doorLead = doorLeadS(
      snapshot.modes,
      tripMode(snapshot, ctx.onwardTripIdx, ctx.toPlatformIdx),
    );
    const calibrationS = (cal.alpha - 1) * movement + cal.betaS;
    const seconds =
      ctx.profile.alightS + movement + doorLead + ctx.profile.personalReserveS + calibrationS;
    return { selected, cal, doorLead, calibrationS, seconds };
  };

  return {
    kind: 'aggressive',
    neededSeconds: (ctx) => parts(ctx)?.seconds ?? null,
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
