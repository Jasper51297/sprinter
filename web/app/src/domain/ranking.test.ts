import type { Itinerary } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { rankAggressive, sortBaseline } from './ranking.ts';

function option(
  id: number,
  pMake: number | null,
  expected: number | null,
  saving: number,
): Itinerary {
  return {
    kind: 'aggressive',
    legs: [],
    departure: 1000 + id,
    arrival: 5000,
    transfers: 1,
    worstSlackBand: 2,
    savingS: saving,
    bet: {
      pMake,
      savingIfMadeS: saving,
      costIfMissedVsBaselineS: 0,
      expectedSavingS: expected,
      freeBet: true,
    },
    label: 'sprinter-estimate',
  };
}

describe('rankAggressive (decision M3)', () => {
  const known1 = option(1, 0.9, 400, 500);
  const known2 = option(2, 0.6, 600, 900);
  const negative = option(3, 0.5, -200, 300);
  const unknownBig = option(4, null, null, 1200);
  const unknownSmall = option(5, null, null, 200);

  it('ranks by expected saving and puts unknown-risk options after known ones', () => {
    expect(rankAggressive([unknownSmall, negative, known1, unknownBig, known2])).toEqual([
      known2,
      known1,
      negative,
      unknownBig,
      unknownSmall,
    ]);
  });

  it('shows every option the server returns (the server applies the confidence floor)', () => {
    expect(rankAggressive([known1, known2, negative])).toHaveLength(3);
  });

  it('sorts baselines by departure', () => {
    const a = { ...option(9, null, null, 0), kind: 'baseline' as const, departure: 30 };
    const b = { ...option(8, null, null, 0), kind: 'baseline' as const, departure: 10 };
    expect(sortBaseline([a, b])).toEqual([b, a]);
  });
});
