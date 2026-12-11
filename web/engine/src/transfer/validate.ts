/**
 * Input checks for the transfer models. A profile, mode configuration or calibration that
 * could make a transfer look shorter than the operator allows (negative reserve, zero or
 * negative speeds, NaN, no door-close lead) is refused loudly instead of producing a plan
 * that boards after the whistle (CLAUDE.md rule 7).
 */
import type { ModeConfig } from '@sprinter/contracts';
import type { CalibrationState, MobilityProfile } from '../contracts.ts';

export class TransferInputError extends Error {
  override name = 'TransferInputError';
}

const isNonNegative = (v: unknown): boolean =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0;
const isPositive = (v: unknown): boolean => isNonNegative(v) && (v as number) > 0;

const checked = new WeakSet<MobilityProfile>();

/**
 * Throws TransferInputError unless every speed is positive and every time non-negative. A
 * profile that passes is frozen (with its escalator settings): it can't be changed afterwards
 * to slip past these checks, and the per-profile caches of the transfer models stay valid.
 * Change a profile by making a new object (`{ ...profile, alightS: 10 }`).
 */
export function validateProfile(profile: MobilityProfile): void {
  if (checked.has(profile)) {
    return;
  }
  const problems = [
    isPositive(profile.flatPaceMps) ? null : 'flatPaceMps must be a positive number',
    isPositive(profile.stairUpMps) ? null : 'stairUpMps must be a positive number',
    isPositive(profile.stairDownMps) ? null : 'stairDownMps must be a positive number',
    isNonNegative(profile.escalator.addedSpeedMps) ? null : 'escalator.addedSpeedMps must be ≥ 0',
    ['stand', 'walk', 'run'].includes(profile.escalator.mode) ? null : 'escalator.mode is unknown',
    isNonNegative(profile.alightS) ? null : 'alightS must be ≥ 0',
    isNonNegative(profile.personalReserveS) ? null : 'personalReserveS must be ≥ 0',
    // Absent (a profile stored before decision M11) means false.
    [true, false, undefined].includes(profile.respectDoorCloseLead as boolean | undefined)
      ? null
      : 'respectDoorCloseLead must be true or false',
    profile.confidenceFloor === null ||
    (isNonNegative(profile.confidenceFloor) && profile.confidenceFloor <= 1)
      ? null
      : 'confidenceFloor must be null or between 0 and 1',
  ].filter((p): p is string => p !== null);
  if (problems.length > 0) {
    throw new TransferInputError(`invalid profile '${profile.id}': ${problems.join('; ')}`);
  }
  Object.freeze(profile.escalator);
  Object.freeze(profile);
  checked.add(profile);
}

/** At least one enabled mode, and finite non-negative times everywhere. */
export function validateModes(modes: ModeConfig): void {
  const list = modes.modes as readonly ModeConfig['modes'][number][];
  if (list.length === 0 || !list.some((m) => m.enabled)) {
    throw new TransferInputError('mode config has no enabled mode');
  }
  const bad = list.find(
    (m) => !isNonNegative(m.door_close_lead_s) || !isNonNegative(m.conservative_change_s),
  );
  if (bad !== undefined || !isNonNegative(modes.cross_mode_change_s)) {
    throw new TransferInputError(
      `mode config has an invalid time${bad === undefined ? '' : ` for ${bad.mode}`}`,
    );
  }
}

/** α must be positive and finite; β and n finite (n ≥ 0). */
export function validateCalibration(calibration: CalibrationState): void {
  for (const [id, p] of Object.entries(calibration.personal)) {
    if (!isPositive(p.alpha) || !isNonNegative(p.n)) {
      throw new TransferInputError(`calibration for profile '${id}' is invalid`);
    }
  }
  for (const [key, p] of Object.entries(calibration.pairs)) {
    if (!Number.isFinite(p.betaS) || !isNonNegative(p.n)) {
      throw new TransferInputError(`calibration for pair '${key}' is invalid`);
    }
  }
}
