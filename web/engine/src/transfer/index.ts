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
  return {
    conservative: createConservativeModel(
      snapshot,
      catalog,
      new ChangeRuleIndex(snapshot),
      calibration,
    ),
    aggressive: createPersonalModel(snapshot, catalog, calibration),
  };
}

/** The cheap "seconds needed" of any transfer model (falls back to `estimate`). */
export function neededSecondsOf(model: TransferModel): (ctx: TransferContext) => number | null {
  const fast = (model as Partial<FastTransferModel>).neededSeconds;
  return fast === undefined
    ? (ctx) => model.estimate(ctx)?.seconds ?? null
    : (ctx) => fast.call(model, ctx);
}
