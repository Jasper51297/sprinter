/**
 * Mobility profiles as edited in the app (decisions M1, M2).
 *
 * The four profiles start from the engine's defaults and every value is editable, within the
 * ranges the server accepts (`PROFILE_LIMITS`, generated from the `MobilityProfile` contract).
 * The profile goes with every search and re-estimate. The operator's door-close lead itself
 * (NS: 20 s, the whistle) is not editable, but whether your personal plans respect it is a
 * switch per profile, off by default (decision M11). Plans that only work by boarding after the
 * whistle always carry a warning (CLAUDE.md rule 7).
 */
import {
  DEFAULT_PROFILES,
  PROFILE_LIMITS,
  PROFILE_ORDER,
  type MobilityProfile,
  type ProfileId,
} from '@sprinter/contracts';

export { DEFAULT_PROFILES, PROFILE_ORDER };

export type ProfileSet = Readonly<Record<ProfileId, MobilityProfile>>;

export type NumericProfileKey =
  'flatPaceMps' | 'stairUpMps' | 'stairDownMps' | 'alightS' | 'personalReserveS';

export interface NumericField {
  readonly key: NumericProfileKey;
  readonly label: string;
  readonly unit: string;
  readonly min: number;
  readonly max: number;
  readonly step: number;
  readonly help: string;
}

export const PROFILE_FIELDS: readonly NumericField[] = [
  {
    key: 'flatPaceMps',
    label: 'Pace on the flat',
    unit: 'm/s',
    ...PROFILE_LIMITS.flatPaceMps,
    step: 0.1,
    help: 'Walking about 1.3, running 3.2, sprinting 4.5.',
  },
  {
    key: 'stairUpMps',
    label: 'Stairs up (vertical)',
    unit: 'm/s',
    ...PROFILE_LIMITS.stairUpMps,
    step: 0.05,
    help: 'Metres of height per second climbing stairs.',
  },
  {
    key: 'stairDownMps',
    label: 'Stairs down (vertical)',
    unit: 'm/s',
    ...PROFILE_LIMITS.stairDownMps,
    step: 0.05,
    help: 'Metres of height per second going down stairs.',
  },
  {
    key: 'alightS',
    label: 'Getting off',
    unit: 's',
    ...PROFILE_LIMITS.alightS,
    step: 1,
    help: 'From the train stopping to you standing on the platform.',
  },
  {
    key: 'personalReserveS',
    label: 'Your reserve',
    unit: 's',
    ...PROFILE_LIMITS.personalReserveS,
    step: 1,
    help: 'Your own margin, on top of the operator door-close lead.',
  },
];

export const ESCALATOR_SPEED = { ...PROFILE_LIMITS.escalatorAddedSpeedMps, step: 0.1 } as const;
/** Confidence floor in percent (0–100), or none. */
export const FLOOR_PERCENT = {
  min: PROFILE_LIMITS.confidenceFloor.min * 100,
  max: PROFILE_LIMITS.confidenceFloor.max * 100,
} as const;

const inRange = (v: unknown, min: number, max: number): v is number =>
  typeof v === 'number' && Number.isFinite(v) && v >= min && v <= max;

/** Problems with a profile, in plain words. Empty when valid. */
export function validateProfile(p: MobilityProfile): string[] {
  const errors: string[] = [];
  for (const f of PROFILE_FIELDS) {
    if (!inRange(p[f.key], f.min, f.max)) {
      errors.push(`${f.label} must be between ${f.min} and ${f.max} ${f.unit}.`);
    }
  }
  if (!inRange(p.escalator.addedSpeedMps, ESCALATOR_SPEED.min, ESCALATOR_SPEED.max)) {
    errors.push(
      `Escalator speed must be between ${ESCALATOR_SPEED.min} and ${ESCALATOR_SPEED.max} m/s.`,
    );
  }
  if (
    p.confidenceFloor !== null &&
    !inRange(
      p.confidenceFloor,
      PROFILE_LIMITS.confidenceFloor.min,
      PROFILE_LIMITS.confidenceFloor.max,
    )
  ) {
    errors.push(
      `Confidence floor must be between ${FLOOR_PERCENT.min} and ${FLOOR_PERCENT.max} %, or off.`,
    );
  }
  return errors;
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/**
 * Rebuild the profile set from what was stored on the phone. Anything missing or outside the
 * server's ranges falls back to the default for that one value, so a stored profile can never
 * make the server refuse a search.
 */
export function sanitizeProfiles(stored: unknown): ProfileSet {
  const result = { ...DEFAULT_PROFILES };
  if (!isObj(stored)) {
    return result;
  }
  for (const id of PROFILE_ORDER) {
    const s = stored[id];
    if (!isObj(s)) {
      continue;
    }
    const d = DEFAULT_PROFILES[id];
    const num = (key: NumericProfileKey): number => {
      const f = PROFILE_FIELDS.find((x) => x.key === key);
      const v = s[key];
      return f !== undefined && inRange(v, f.min, f.max) ? v : d[key];
    };
    const esc = isObj(s['escalator']) ? s['escalator'] : {};
    const mode = esc['mode'];
    const floor = s['confidenceFloor'];
    result[id] = {
      ...d,
      // Profiles stored before decision M11 have no value: off.
      respectDoorCloseLead: s['respectDoorCloseLead'] === true,
      flatPaceMps: num('flatPaceMps'),
      stairUpMps: num('stairUpMps'),
      stairDownMps: num('stairDownMps'),
      alightS: num('alightS'),
      personalReserveS: num('personalReserveS'),
      escalator: {
        mode: mode === 'stand' || mode === 'walk' || mode === 'run' ? mode : d.escalator.mode,
        addedSpeedMps: inRange(esc['addedSpeedMps'], ESCALATOR_SPEED.min, ESCALATOR_SPEED.max)
          ? esc['addedSpeedMps']
          : d.escalator.addedSpeedMps,
      },
      confidenceFloor:
        floor === null ||
        inRange(floor, PROFILE_LIMITS.confidenceFloor.min, PROFILE_LIMITS.confidenceFloor.max)
          ? floor
          : d.confidenceFloor,
    };
  }
  return result;
}

export function isProfileId(v: unknown): v is ProfileId {
  return typeof v === 'string' && (PROFILE_ORDER as readonly string[]).includes(v);
}

/** Default profile for a fresh install: Running (decision M10, 2026-12-11). */
export const DEFAULT_PROFILE_ID: ProfileId = 'running';
