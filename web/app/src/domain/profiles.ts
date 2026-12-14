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
import { t, type Key } from '../i18n/index.ts';

export { DEFAULT_PROFILES, PROFILE_ORDER };

export type ProfileSet = Readonly<Record<ProfileId, MobilityProfile>>;

export type NumericProfileKey =
  'flatPaceMps' | 'stairUpMps' | 'stairDownMps' | 'alightS' | 'personalReserveS';

export interface NumericField {
  readonly key: NumericProfileKey;
  /** The unit, the same in every language ('m/s', 's'). */
  readonly unit: string;
  readonly min: number;
  readonly max: number;
  readonly step: number;
}

export const PROFILE_FIELDS: readonly NumericField[] = [
  { key: 'flatPaceMps', unit: 'm/s', ...PROFILE_LIMITS.flatPaceMps, step: 0.1 },
  { key: 'stairUpMps', unit: 'm/s', ...PROFILE_LIMITS.stairUpMps, step: 0.05 },
  { key: 'stairDownMps', unit: 'm/s', ...PROFILE_LIMITS.stairDownMps, step: 0.05 },
  { key: 'alightS', unit: 's', ...PROFILE_LIMITS.alightS, step: 1 },
  { key: 'personalReserveS', unit: 's', ...PROFILE_LIMITS.personalReserveS, step: 1 },
];

const FIELD_LABEL = {
  flatPaceMps: 'profiles.field.flatPace',
  stairUpMps: 'profiles.field.stairUp',
  stairDownMps: 'profiles.field.stairDown',
  alightS: 'profiles.field.alight',
  personalReserveS: 'profiles.field.reserve',
} as const satisfies Record<NumericProfileKey, Key>;

const FIELD_HELP = {
  flatPaceMps: 'profiles.field.flatPaceHelp',
  stairUpMps: 'profiles.field.stairUpHelp',
  stairDownMps: 'profiles.field.stairDownHelp',
  alightS: 'profiles.field.alightHelp',
  personalReserveS: 'profiles.field.reserveHelp',
} as const satisfies Record<NumericProfileKey, Key>;

/** A value's name in the active language ('Pace on the flat'). */
export function fieldLabel(key: NumericProfileKey): string {
  return t(FIELD_LABEL[key]);
}

/** What a value means, in the active language. */
export function fieldHelp(key: NumericProfileKey): string {
  return t(FIELD_HELP[key]);
}

const PROFILE_NAME = {
  relaxed: 'profiles.name.relaxed',
  brisk: 'profiles.name.brisk',
  running: 'profiles.name.running',
  sprint: 'profiles.name.sprint',
} as const satisfies Record<ProfileId, Key>;

/** A default profile's name in the active language ('Running'; Dutch 'Hardlopen'). */
export function profileName(id: ProfileId): string {
  return t(PROFILE_NAME[id]);
}

/**
 * The name to show for a profile: its default name in the active language while the server
 * stores the default (English) label, else the stored label as it is.
 */
export function profileLabel(profile: Pick<MobilityProfile, 'id' | 'label'>): string {
  return isProfileId(profile.id) && profile.label === DEFAULT_PROFILES[profile.id].label
    ? profileName(profile.id)
    : profile.label;
}

export const ESCALATOR_SPEED = { ...PROFILE_LIMITS.escalatorAddedSpeedMps, step: 0.1 } as const;
/** Confidence floor in percent (0–100), or none. */
export const FLOOR_PERCENT = {
  min: PROFILE_LIMITS.confidenceFloor.min * 100,
  max: PROFILE_LIMITS.confidenceFloor.max * 100,
} as const;

const inRange = (v: unknown, min: number, max: number): v is number =>
  typeof v === 'number' && Number.isFinite(v) && v >= min && v <= max;

/** Problems with a profile, in plain words in the active language. Empty when valid. */
export function validateProfile(p: MobilityProfile): string[] {
  const errors: string[] = [];
  for (const f of PROFILE_FIELDS) {
    if (!inRange(p[f.key], f.min, f.max)) {
      errors.push(
        t('profiles.error.range', {
          field: fieldLabel(f.key),
          min: f.min,
          max: f.max,
          unit: f.unit,
        }),
      );
    }
  }
  if (!inRange(p.escalator.addedSpeedMps, ESCALATOR_SPEED.min, ESCALATOR_SPEED.max)) {
    errors.push(
      t('profiles.error.escalator', { min: ESCALATOR_SPEED.min, max: ESCALATOR_SPEED.max }),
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
    errors.push(t('profiles.error.floor', { min: FLOOR_PERCENT.min, max: FLOOR_PERCENT.max }));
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
