import { describe, expect, it } from 'vitest';
import { DEFAULT_PROFILES, sanitizeProfiles, validateProfile } from './profiles.ts';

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
});
