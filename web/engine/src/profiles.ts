/**
 * Default mobility profiles (decisions M1, M2 and M11 in docs/decisions.md).
 *
 * These are starting points, not truths: every value is editable in the app and is calibrated
 * from your logged outcomes. The operator's door-close lead (NS: 20 s before the published
 * departure, when the whistle blows) is not a profile number: it comes from config/modes.yaml.
 * Whether your personal plans respect it is a profile switch, `respectDoorCloseLead`, off by
 * default (M11): transfers that only work by boarding after the whistle are then offered and
 * flagged `boards-after-whistle`. When it is on, no profile value or calibration can reduce it.
 * Official-style results and fallbacks always respect it. `personalReserveS` is your own margin.
 */
import type { MobilityProfile, ProfileId } from './contracts.ts';

export const DEFAULT_PROFILES: Readonly<Record<ProfileId, MobilityProfile>> = {
  relaxed: {
    id: 'relaxed',
    label: 'Relaxed',
    flatPaceMps: 1.3,
    stairUpMps: 0.25,
    stairDownMps: 0.3,
    escalator: { mode: 'stand', addedSpeedMps: 0 },
    alightS: 20,
    personalReserveS: 10,
    respectDoorCloseLead: false,
    liftPolicy: 'only-if-no-alternative',
    confidenceFloor: null,
  },
  brisk: {
    id: 'brisk',
    label: 'Brisk',
    flatPaceMps: 1.8,
    stairUpMps: 0.35,
    stairDownMps: 0.45,
    escalator: { mode: 'walk', addedSpeedMps: 0.7 },
    alightS: 12,
    personalReserveS: 5,
    respectDoorCloseLead: false,
    liftPolicy: 'only-if-no-alternative',
    confidenceFloor: null,
  },
  running: {
    id: 'running',
    label: 'Running',
    flatPaceMps: 3.2,
    stairUpMps: 0.55,
    stairDownMps: 0.6,
    escalator: { mode: 'walk', addedSpeedMps: 1.0 },
    alightS: 8,
    personalReserveS: 3,
    respectDoorCloseLead: false,
    liftPolicy: 'only-if-no-alternative',
    confidenceFloor: null,
  },
  sprint: {
    id: 'sprint',
    label: 'Sprint',
    flatPaceMps: 4.5,
    stairUpMps: 0.75,
    stairDownMps: 0.7,
    escalator: { mode: 'run', addedSpeedMps: 1.3 },
    alightS: 5,
    personalReserveS: 0,
    respectDoorCloseLead: false,
    liftPolicy: 'only-if-no-alternative',
    confidenceFloor: null,
  },
};

export const PROFILE_ORDER: readonly ProfileId[] = ['relaxed', 'brisk', 'running', 'sprint'];
