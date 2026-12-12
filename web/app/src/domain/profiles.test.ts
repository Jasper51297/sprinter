import { PROFILE_LIMITS } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import {
  DEFAULT_PROFILES,
  ESCALATOR_SPEED,
  FLOOR_PERCENT,
  PROFILE_FIELDS,
  sanitizeProfiles,
  validateProfile,
} from './profiles.ts';

describe('profiles', () => {
  it('accepts the engine defaults (decision M1)', () => {
    for (const p of Object.values(DEFAULT_PROFILES)) {
      expect(validateProfile(p)).toEqual([]);
    }
  });

  it('explains out-of-range values', () => {
    const errors = validateProfile({
      ...DEFAULT_PROFILES.brisk,
      flatPaceMps: 0,
      confidenceFloor: 1.5,
    });
    expect(errors).toHaveLength(2);
    expect(errors[0]).toContain('Pace on the flat');
  });

  it('rebuilds a stored set, falling back per value', () => {
    const restored = sanitizeProfiles({
      sprint: { flatPaceMps: 5.1, alightS: -4, escalator: { mode: 'run', addedSpeedMps: 99 } },
      brisk: 'garbage',
    });
    expect(restored.sprint.flatPaceMps).toBe(5.1);
    expect(restored.sprint.alightS).toBe(DEFAULT_PROFILES.sprint.alightS);
    expect(restored.sprint.escalator).toEqual(DEFAULT_PROFILES.sprint.escalator);
    expect(restored.brisk).toEqual(DEFAULT_PROFILES.brisk);
    expect(sanitizeProfiles(null)).toEqual(DEFAULT_PROFILES);
  });

  it('keeps the door-close lead itself out of profiles; only the switch (M11, off by default)', () => {
    for (const p of Object.values(sanitizeProfiles({}))) {
      expect(Object.keys(p).filter((k) => /door/i.test(k))).toEqual(['respectDoorCloseLead']);
      expect(p.respectDoorCloseLead).toBe(false);
    }
    // Stored on: kept. Stored before M11 (no field) or nonsense: off.
    expect(
      sanitizeProfiles({ brisk: { respectDoorCloseLead: true } }).brisk.respectDoorCloseLead,
    ).toBe(true);
    expect(sanitizeProfiles({ brisk: { flatPaceMps: 2 } }).brisk.respectDoorCloseLead).toBe(false);
    expect(
      sanitizeProfiles({ brisk: { respectDoorCloseLead: 'yes' } }).brisk.respectDoorCloseLead,
    ).toBe(false);
  });

  it("offers exactly the server's ranges (MobilityProfile in sprinter_contracts/search.py)", () => {
    const ranges = Object.fromEntries(PROFILE_FIELDS.map((f) => [f.key, [f.min, f.max]]));
    expect(ranges).toEqual({
      flatPaceMps: [0.5, 8],
      stairUpMps: [0.1, 2],
      stairDownMps: [0.1, 2],
      alightS: [0, 120],
      personalReserveS: [0, 120],
    });
    for (const f of PROFILE_FIELDS) {
      expect([f.min, f.max]).toEqual([PROFILE_LIMITS[f.key].min, PROFILE_LIMITS[f.key].max]);
    }
    expect([ESCALATOR_SPEED.min, ESCALATOR_SPEED.max]).toEqual([0, 3]);
    expect([FLOOR_PERCENT.min, FLOOR_PERCENT.max]).toEqual([0, 100]);
  });

  it('accepts the bounds themselves and refuses just beyond them', () => {
    const at = (patch: Partial<typeof DEFAULT_PROFILES.running>) =>
      validateProfile({ ...DEFAULT_PROFILES.running, ...patch });
    expect(at({ flatPaceMps: 0.5, stairUpMps: 2, alightS: 0, personalReserveS: 120 })).toEqual([]);
    expect(at({ confidenceFloor: 0 })).toEqual([]);
    expect(at({ confidenceFloor: 1 })).toEqual([]);
    expect(at({ escalator: { mode: 'run', addedSpeedMps: 3 } })).toEqual([]);
    expect(at({ flatPaceMps: 8.01 })).toHaveLength(1);
    expect(at({ stairDownMps: 0.09 })).toHaveLength(1);
    expect(at({ personalReserveS: 121 })).toHaveLength(1);
    expect(at({ escalator: { mode: 'run', addedSpeedMps: 3.1 } })).toEqual([
      'Escalator speed must be between 0 and 3 m/s.',
    ]);
    expect(at({ confidenceFloor: 1.01 })).toEqual([
      'Confidence floor must be between 0 and 100 %, or off.',
    ]);
    // A stored profile outside the ranges never reaches the server.
    expect(sanitizeProfiles({ running: { flatPaceMps: 9 } }).running.flatPaceMps).toBe(3.2);
    expect(sanitizeProfiles({ running: { confidenceFloor: 0 } }).running.confidenceFloor).toBe(0);
  });
});
