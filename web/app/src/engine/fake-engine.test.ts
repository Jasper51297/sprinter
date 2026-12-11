import type { Itinerary, MobilityProfile, Query, TransferLeg } from '@sprinter/engine';
import { describe, expect, it } from 'vitest';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { rankAggressive } from '../domain/ranking.ts';
import { T0 } from '../test/fixtures.ts';
import { createFakeEngine, normalCdf, personalEstimate } from './fake-engine.ts';

const engine = createFakeEngine(T0);
const query = (profile: MobilityProfile, extra: Partial<Query> = {}): Query => ({
  from: 'stoparea:sdm',
  to: 'stoparea:asd',
  departAfter: T0,
  windowS: 3600,
  profile,
  maxTransfers: 3,
  ...extra,
});
/** The demo numbers below were designed with the whistle respected (M11: off by default). */
const withWhistle = (p: MobilityProfile): MobilityProfile => ({ ...p, respectDoorCloseLead: true });
const tight = (it: Itinerary): TransferLeg =>
  it.legs.find((l): l is TransferLeg => l.kind === 'transfer' && l.tight)!;

describe('FakeEngine (demo data)', () => {
  it('lists the demo stations and says it is demo data', async () => {
    const stations = await engine.stations();
    expect(stations.map((s) => s.code)).toContain('ut');
    expect(stations[0]!.name).toBe('Amsterdam Centraal');
    const status = await engine.status();
    expect(status.demo).toBe(true);
    expect(status.doorCloseLeadS).toEqual({ rail: 20, metro: 20 });
  });

  it('returns baselines and four bets for a brisk traveller', async () => {
    const { result, lookup } = await engine.search(query(withWhistle(DEFAULT_PROFILES.brisk)));
    expect(result.baseline).toHaveLength(4);
    expect(result.baseline.every((b) => b.label === 'baseline' && b.bet === null)).toBe(true);
    expect(result.aggressive).toHaveLength(4);
    expect(result.aggressive.every((a) => a.label === 'sprinter-estimate')).toBe(true);
    const [a1, a2, a3, a4] = result.aggressive as [Itinerary, Itinerary, Itinerary, Itinerary];

    // 1: cross-platform, known risk, free bet.
    expect(tight(a1).slackS).toBe(65.2);
    expect(tight(a1).risk).toMatchObject({ pMake: 0.91, band: 'high' });
    expect(a1.bet).toEqual({
      pMake: 0.91,
      savingIfMadeS: 540,
      costIfMissedVsBaselineS: 0,
      expectedSavingS: 491,
      freeBet: true,
    });
    // 2: tunnel with stairs + escalator, safety flags, known risk.
    expect(tight(a2).needed.safetyFlags).toEqual(['crowded', 'narrow_platform']);
    expect(tight(a2).needed.path.segments.map((s) => s.kind)).toEqual([
      'platform',
      'stairs',
      'walk',
      'escalator',
    ]);
    expect(tight(a2).risk.band).toBe('low');
    // 3: no station map, so the chance is unknown (never a guess).
    expect(tight(a3).risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(a3.bet?.expectedSavingS).toBeNull();
    expect(tight(a3).needed.assumptions.join(' ')).toContain('no station map');
    // 4: not a free bet: missing it costs 22 minutes.
    expect(a4.bet?.freeBet).toBe(false);
    expect(a4.bet?.costIfMissedVsBaselineS).toBe(1320);
    expect(tight(a4).fallback?.costVsPlanS).toBe(1800);
    expect(lookup.trips[tight(a4).onwardTripIdx]?.trainNumber).toBe('3517');

    // Ranked: known by expected saving, unknown last (M3).
    const ranked = rankAggressive(result.aggressive, null).ranked;
    expect(ranked).toEqual([a1, a2, a4, a3]);
  });

  it('keeps the time breakdown consistent and never below the door-close lead', async () => {
    const { result } = await engine.search(query(withWhistle(DEFAULT_PROFILES.sprint)));
    for (const it of result.aggressive) {
      const t = tight(it);
      const b = t.needed.breakdown;
      const sum =
        b.alight + b.onPlatform + b.horizontal + b.vertical + b.gates + b.doorLead + b.reserve;
      expect(t.needed.seconds).toBeCloseTo(sum, 5);
      expect(b.doorLead).toBe(20);
      expect(t.slackS).toBeCloseTo(t.availableS - t.needed.seconds, 5);
      expect(t.availableS).toBeLessThan(t.conservativeNeededS!);
    }
  });

  it('leaves the whistle out by default and warns when a bet needs boarding after it', async () => {
    const { result } = await engine.search(query(DEFAULT_PROFILES.brisk));
    for (const it of result.aggressive) {
      expect(tight(it).needed.breakdown.doorLead).toBe(0);
    }
    // A slow getter-off (82 s) leaves the first bet only 15 s: under the 20 s lead.
    const slow = { ...DEFAULT_PROFILES.brisk, alightS: 82 };
    const first = tight((await engine.search(query(slow))).result.aggressive[0]!);
    expect(first.slackS).toBeLessThan(20);
    expect(first.risk.drivers[0]?.kind).toBe('boards-after-whistle');
    expect(first.risk.pMake).not.toBeNull();
    // Respecting the whistle: no warning anywhere.
    for (const it of (await engine.search(query(withWhistle(slow)))).result.aggressive) {
      expect(tight(it).risk.drivers.map((d) => d.kind)).not.toContain('boards-after-whistle');
    }
  });

  it('drops bets a relaxed traveller cannot physically make', async () => {
    const { result } = await engine.search(query(DEFAULT_PROFILES.relaxed));
    expect(result.aggressive).toHaveLength(1);
  });

  it('respects maxTransfers and unknown stations', async () => {
    const direct = await engine.search(query(DEFAULT_PROFILES.brisk, { maxTransfers: 0 }));
    expect(direct.result.baseline).toHaveLength(1);
    expect(direct.result.aggressive).toHaveLength(0);
    const none = await engine.search(query(DEFAULT_PROFILES.brisk, { to: 'stoparea:nowhere' }));
    expect(none.result.baseline).toHaveLength(0);
  });

  it('times are relative to the departure time, also after midnight', async () => {
    const late = T0 + 9.5 * 3600; // 23:30 in Amsterdam
    const { result } = await engine.search(query(DEFAULT_PROFILES.brisk, { departAfter: late }));
    expect(result.baseline[0]!.departure).toBe(late + 4 * 60);
  });

  it('re-estimates the walk for a newly assigned platform', async () => {
    const { result } = await engine.search(query(DEFAULT_PROFILES.brisk));
    const t = tight(result.aggressive[0]!);
    const est = await engine.reestimate({
      complexIdx: t.complexIdx,
      fromPlatformIdx: t.from.plannedIdx,
      toPlatformCode: '12',
      inboundTripIdx: t.inboundTripIdx,
      onwardTripIdx: t.onwardTripIdx,
      at: T0,
      profile: DEFAULT_PROFILES.brisk,
    });
    expect(est?.geometry).toBe('heuristic');
    const unknown = await engine.reestimate({
      complexIdx: t.complexIdx,
      fromPlatformIdx: t.from.plannedIdx,
      toPlatformCode: '99',
      inboundTripIdx: t.inboundTripIdx,
      onwardTripIdx: t.onwardTripIdx,
      at: T0,
      profile: DEFAULT_PROFILES.brisk,
    });
    expect(unknown).toBeNull();
  });

  it('uses the documented transfer formula', () => {
    const est = personalEstimate(
      DEFAULT_PROFILES.relaxed,
      {
        horizontal_m: 13,
        stairs_up_rise_m: 2.5,
        stairs_down_rise_m: 0,
        escalators: [{ direction: 'up', length_m: 10, rise_m: 4 }],
        lifts: 1,
        safety_flags: [],
        geometry: 'osm',
        segments: [],
      },
      20,
    );
    // relaxed stands on escalators: 3 + 10 / 0.5 = 23 s; lift 90 s; stairs 2.5 / 0.25 = 10 s.
    expect(est.breakdown.vertical).toBe(123);
    expect(est.breakdown.horizontal).toBe(10);
    expect(normalCdf(0)).toBeCloseTo(0.5, 6);
    expect(normalCdf(1.96)).toBeCloseTo(0.975, 3);
  });
});
