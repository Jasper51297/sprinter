/**
 * Decision M11: the NS door-close lead (the whistle) is a profile option, off by default.
 * Personal plans may then board after the whistle, flagged `boards-after-whistle`; the
 * official-style pass 1 and every fallback are unaffected.
 */
import { describe, expect, it } from 'vitest';
import type { DelayModel } from '@sprinter/contracts';
import type { Itinerary, MobilityProfile, Query, TransferLeg } from './contracts.ts';
import { SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createRiskModel } from './risk/index.ts';
import { network, type BuiltNetwork } from './testing/dsl.ts';
import { createTransferModels } from './transfer/index.ts';

const on = (p: MobilityProfile): MobilityProfile => ({ ...p, respectDoorCloseLead: true });
const transfers = (it: Itinerary) => it.legs.filter((l): l is TransferLeg => l.kind === 'transfer');
const kinds = (l: TransferLeg) => l.risk.drivers.map((d) => d.kind);

const PUNCTUAL: DelayModel = {
  format_version: 1,
  built_at: 0,
  source: 'test',
  months: [],
  bin_edges_s: [0, 60, 7200],
  entries: [
    {
      level: 'global',
      series: null,
      station: null,
      bucket: null,
      n: 50,
      arrival_delay_counts: [50, 0],
      p_platform_change: null,
    },
  ],
};

function engineFor(net: BuiltNetwork, delayModel?: DelayModel) {
  return new SprinterEngine(
    net.snapshot,
    createTransferModels(net.snapshot, net.stations),
    createRiskModel(net.snapshot, delayModel),
  );
}

/** o → s (1a) 08:10, then s (1b) at 08:10:15 → d: 15 s on one physical platform. */
const cross = network()
  .station('o', 'O', ['1'])
  .station('s', 'S', ['1a', '1b'])
  .station('d', 'D', ['1'])
  .trip('SPR 1', [
    ['o', '1', '08:00'],
    ['s', '1a', '08:10'],
  ])
  .trip('SPR 2', [
    ['s', '1b', '08:10:15'],
    ['d', '1', '08:30'],
  ])
  .trip('SPR 3', [
    ['s', '1b', '08:40'],
    ['d', '1', '09:00'],
  ])
  .walk('s', '1a', '1b', { horizontal_m: 10, geometry: 'osm' })
  .build();

const query = (net: BuiltNetwork, profile: MobilityProfile, over: Partial<Query> = {}): Query => ({
  from: 'stoparea:o',
  to: 'stoparea:d',
  departAfter: net.time('07:55'),
  windowS: 600,
  profile,
  maxTransfers: 2,
  ...over,
});

describe('decision M11: the whistle is a profile option', () => {
  it('offers boarding after the whistle when it is off, flagged and still with a probability', () => {
    // Sprint without the lead: 5 + (20 + 10) / 4.5 = 11.7 s needed for 15 s; slack 3.3 s < 20 s.
    const off = engineFor(cross, PUNCTUAL).search(query(cross, DEFAULT_PROFILES.sprint));
    const leg = transfers(off.aggressive[0]!)[0]!;
    expect(leg.needed.breakdown.doorLead).toBe(0);
    expect(leg.slackS).toBeLessThan(20);
    expect(kinds(leg)[0]).toBe('boards-after-whistle');
    expect(leg.risk.pMake).not.toBeNull();
    expect(off.aggressive[0]!.bet?.expectedSavingS).not.toBeNull();
    // With the whistle respected it needs 31.7 s and is not offered.
    const respected = engineFor(cross, PUNCTUAL).search(query(cross, on(DEFAULT_PROFILES.sprint)));
    expect(respected.aggressive).toEqual([]);
  });

  it('adds the warning only when the slack is shorter than the door-close lead', () => {
    // Running at a 2-minute change on one physical platform: ~32 s needed, slack ~88 s ≥ 20 s.
    const roomy = network()
      .station('o', 'O', ['1'])
      .station('s', 'S', ['1a', '1b'])
      .station('d', 'D', ['1'])
      .trip('SPR 1', [
        ['o', '1', '08:00'],
        ['s', '1a', '08:10'],
      ])
      .trip('SPR 2', [
        ['s', '1b', '08:12'],
        ['d', '1', '08:30'],
      ])
      .rule('s', '1a', '1b', 2, { minS: 180 })
      .build();
    const it = engineFor(roomy).search(query(roomy, DEFAULT_PROFILES.running)).aggressive[0]!;
    const leg = transfers(it)[0]!;
    expect(leg.slackS).toBeGreaterThanOrEqual(20);
    expect(kinds(leg)).not.toContain('boards-after-whistle');
    // Respecting the whistle never adds it either.
    const respected = engineFor(roomy).search(query(roomy, on(DEFAULT_PROFILES.running)));
    for (const x of [...respected.aggressive, ...respected.baseline]) {
      for (const l of transfers(x)) expect(kinds(l)).not.toContain('boards-after-whistle');
    }
  });

  it('leaves pass 1 and every fallback unchanged whichever way the profile is set', () => {
    for (const base of Object.values(DEFAULT_PROFILES)) {
      // With a delay model, so the risk is a real number that could differ (review round 2).
      const offPlan = engineFor(cross, PUNCTUAL).plan(query(cross, base, { windowS: 3600 }));
      const onPlan = engineFor(cross, PUNCTUAL).plan(query(cross, on(base), { windowS: 3600 }));
      expect(onPlan.pass1).toEqual(offPlan.pass1);
      const shape = (it: Itinerary) => ({
        departure: it.departure,
        arrival: it.arrival,
        transfers: transfers(it).map((l) => [
          l.conservativeNeededS,
          l.needed.seconds,
          l.availableS,
          l.risk,
          l.requiredPaceMps,
        ]),
      });
      expect(onPlan.result.baseline.map(shape)).toEqual(offPlan.result.baseline.map(shape));
    }
    // The fallback of the after-the-whistle bet is the official continuation (SPR 3).
    const off = engineFor(cross).search(query(cross, DEFAULT_PROFILES.sprint));
    const fallback = transfers(off.aggressive[0]!)[0]!.fallback!;
    expect(fallback.arrival).toBe(cross.time('09:00'));
    const direct = engineFor(cross).fallbackFrom(
      { complexId: 'stoparea:s', platformId: 's-1a', time: cross.time('08:10') },
      'stoparea:d',
      [cross.snapshot.trips[cross.tripIdx('SPR 2')]!.id],
    );
    expect(direct?.arrival).toBe(fallback.arrival);
  });
});
