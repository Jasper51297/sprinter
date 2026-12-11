import { describe, expect, it } from 'vitest';
import { DEFAULT_PROFILES, PROFILE_ORDER } from './profiles.ts';

describe('default profiles (decisions M1, M2)', () => {
  const profiles = PROFILE_ORDER.map((id) => DEFAULT_PROFILES[id]);

  it('are keyed by their own id, in order relaxed -> sprint', () => {
    expect(profiles.map((p) => p.id)).toEqual(['relaxed', 'brisk', 'running', 'sprint']);
  });

  it('get strictly faster on the flat and up the stairs', () => {
    for (let i = 1; i < profiles.length; i++) {
      expect(profiles[i]!.flatPaceMps).toBeGreaterThan(profiles[i - 1]!.flatPaceMps);
      expect(profiles[i]!.stairUpMps).toBeGreaterThan(profiles[i - 1]!.stairUpMps);
      expect(profiles[i]!.alightS).toBeLessThan(profiles[i - 1]!.alightS);
    }
  });

  it('cap stair descent below ascent effort for the fast profiles (fall risk)', () => {
    expect(DEFAULT_PROFILES.sprint.stairDownMps).toBeLessThan(DEFAULT_PROFILES.sprint.stairUpMps);
  });

  it('never have a negative personal reserve; the door-close lead is not a profile field', () => {
    for (const p of profiles) {
      expect(p.personalReserveS).toBeGreaterThanOrEqual(0);
      expect(p).not.toHaveProperty('doorCloseLeadS');
      expect(p.confidenceFloor).toBeNull();
    }
  });
});
