/**
 * Transfer models: how long a change between two platforms of one complex takes.
 *
 *   const models = createTransferModels(snapshot, stationArtefacts, calibration);
 *   models.aggressive.estimate(ctx)   // pass 2: your personal, platform-pair-specific model
 *   models.conservative.estimate(ctx) // pass 1 and fallbacks: NS-style official change times
 *
 * `stations` maps complex id → station artefact (from data/stations/*.json). A missing artefact
 * or pair means heuristic geometry, never an error.
 */
import type { StationArtefact } from '@sprinter/contracts';
import type {
  CalibrationState,
  TimetableSnapshot,
  TransferContext,
  TransferModel,
  TransferModels,
} from '../contracts.ts';
import { createConservativeModel } from './conservative.ts';
import { PathCatalog } from './paths.ts';
import {
  createPersonalModel,
  type FastTransferModel,
  type PersonalTransferModel,
} from './personal.ts';
import { ChangeRuleIndex } from './rules.ts';
import { validateCalibration, validateModes } from './validate.ts';

export type { FastTransferModel, PersonalTransferModel } from './personal.ts';
export {
  TransferInputError,
  validateCalibration,
  validateModes,
  validateProfile,
} from './validate.ts';
export { doorLeadS, gatesS, tripMode } from './modes.ts';
export { ChangeRuleIndex, type RuleOutcome } from './rules.ts';
export { pairOutcomes } from './calibration.ts';
export * from './constants.ts';

export interface SprinterTransferModels extends TransferModels {
  readonly conservative: FastTransferModel;
  readonly aggressive: PersonalTransferModel;
}

/** Conservative models made here: their times are bounded by `officialChangeBoundS`. */
const OWN_CONSERVATIVE = new WeakSet<TransferModel>();

/**
 * The largest time the conservative model below can require for a change that no rule forbids
 * (ModeConfig times, NS standard change times, type 2 minimums), or Infinity when it cannot be
 * bounded: a rule that forbids changes without naming the inbound trip, or a model not made by
 * `createTransferModels`. The search uses it to tell when a designated connection can matter.
 */
export function officialChangeBoundS(snapshot: TimetableSnapshot, model: TransferModel): number {
  if (!OWN_CONSERVATIVE.has(model)) {
    return Infinity;
  }
  if (snapshot.changeRules.some((r) => r.fromTripIdx === null && r.transferType === 3)) {
    return Infinity;
  }
  let bound = snapshot.modes.cross_mode_change_s;
  for (const m of snapshot.modes.modes) bound = Math.max(bound, m.conservative_change_s);
  for (const c of snapshot.complexes) bound = Math.max(bound, c.standardChangeS ?? 0);
  for (const r of snapshot.changeRules) bound = Math.max(bound, r.minTransferTimeS ?? 0);
  return bound;
}

export function createTransferModels(
  snapshot: TimetableSnapshot,
  stations: ReadonlyMap<string, StationArtefact> = new Map(),
  calibration?: CalibrationState,
): SprinterTransferModels {
  validateModes(snapshot.modes);
  if (calibration !== undefined) {
    validateCalibration(calibration);
  }
  const catalog = new PathCatalog(snapshot, stations);
  const models = {
    conservative: createConservativeModel(
      snapshot,
      catalog,
      new ChangeRuleIndex(snapshot),
      calibration,
    ),
    aggressive: createPersonalModel(snapshot, catalog, calibration),
  };
  OWN_CONSERVATIVE.add(models.conservative);
  return models;
}

/** The cheap "seconds needed" of any transfer model (falls back to `estimate`). */
export function neededSecondsOf(model: TransferModel): (ctx: TransferContext) => number | null {
  const fast = (model as Partial<FastTransferModel>).neededSeconds;
  return fast === undefined
    ? (ctx) => model.estimate(ctx)?.seconds ?? null
    : (ctx) => fast.call(model, ctx);
}
