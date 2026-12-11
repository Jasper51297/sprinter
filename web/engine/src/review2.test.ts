/**
 * Regression tests for the second independent engine review. Each `describe` is one finding;
 * the networks are the reviewer's reproductions (e1, e2, e2b, e4, e6).
 */
import { describe, expect, it } from 'vitest';
import type { DelayModel } from '@sprinter/contracts';
import type {
  CalibrationState,
  Itinerary,
  MobilityProfile,
  Query,
  TransferLeg,
} from './contracts.ts';
import { SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createRiskModel } from './risk/index.ts';
import { network, type BuiltNetwork } from './testing/dsl.ts';
import { createTransferModels, TransferInputError } from './transfer/index.ts';

function engineFor(net: BuiltNetwork, delayModel?: DelayModel, calibration?: CalibrationState) {
  const snap = net.snapshot;
  return new SprinterEngine(
    snap,
    createTransferModels(snap, net.stations, calibration),
    createRiskModel(snap, delayModel, calibration),
  );
}

function q(
  net: BuiltNetwork,
  from: string,
  to: string,
  time: string,
  over: Partial<Query> = {},
): Query {
  return {
    from: `stoparea:${from}`,
    to: `stoparea:${to}`,
    departAfter: net.time(time),
    windowS: 3600,
    profile: DEFAULT_PROFILES.running,
    maxTransfers: 3,
    ...over,
  };
}

const tripId = (net: BuiltNetwork, label: string) => net.snapshot.trips[net.tripIdx(label)]!.id;
const trains = (it: Itinerary) =>
  it.legs.flatMap((l) => (l.kind === 'ride' ? [l.tripId.split('@')[0]] : []));
const transfers = (it: Itinerary) => it.legs.filter((l): l is TransferLeg => l.kind === 'transfer');

const PUNCTUAL: DelayModel = {
  format_version: 1,
  built_at: 0,
  source: 'test',
  months: [],
  bin_edges_s: [0, 60, 120, 7200],
  entries: [
    {
      level: 'global',
      series: null,
      station: null,
      bucket: null,
      n: 100,
      arrival_delay_counts: [90, 10, 0],
      p_platform_change: null,
    },
  ],
};

/** o → x (IC 1), then the x → b line (IC 10, IC 20), then b → d (IC 30). Friday 20261211. */
function line(withIc10: boolean, ic30 = '09:01:15') {
  let b = network()
    .station('o', 'O', ['1'])
    .station('x', 'X', ['1', '2'])
    .station('b', 'B', ['1', '2'])
    .station('d', 'D', ['1'])
    .trip('IC 1', [
      ['o', '1', '08:30'],
      ['x', '2', '08:40'],
    ]);
  if (withIc10) {
    b = b.trip('IC 10', [
      ['x', '1', '08:50'],
      ['b', '1', '08:59'],
    ]);
  }
  return b
    .trip('IC 20', [
      ['x', '1', '08:51:30'],
      ['b', '1', '09:00:30'],
    ])
    .trip('IC 25', [
      ['x', '1', '09:20'],
      ['b', '1', '09:29'],
    ])
    .trip('IC 30', [
      ['b', '2', ic30],
      ['d', '1', '09:30'],
    ])
    .walk('b', '1', '2', { horizontal_m: 30, geometry: 'osm' })
    .walk('x', '2', '1', { horizontal_m: 30, geometry: 'osm' })
    .build();
}

/** β on B 1 → 2: +120 s in the peak (until 09:00), 0 off-peak. */
const PEAK_SLOWER: CalibrationState = {
  version: 1,
  personal: {} as CalibrationState['personal'],
  pairs: {
    'stoparea:b|b-1|b-2|weekday-peak': { betaS: 120, sigmaS: 5, n: 10 },
    'stoparea:b|b-1|b-2|weekday-offpeak': { betaS: 0, sigmaS: 5, n: 10 },
  },
};

describe('round 2, finding 1: calibration buckets keep "arriving earlier is never worse"', () => {
  const sprint = DEFAULT_PROFILES.sprint;

  it('an earlier train on the same line no longer hides the journey (reviewer e2)', () => {
    for (const withIc10 of [false, true]) {
      const net = line(withIc10);
      const r = engineFor(net, undefined, PEAK_SLOWER).search(
        q(net, 'o', 'd', '08:25', { profile: sprint }),
      );
      expect([...r.baseline, ...r.aggressive].map((it) => it.arrival)).toContain(net.time('09:30'));
    }
  });

  it('waits for the off-peak walk when that makes you ready sooner, and says so', () => {
    const net = line(true);
    const models = createTransferModels(net.snapshot, net.stations, PEAK_SLOWER);
    const ctx = {
      complexIdx: net.snapshot.platforms[net.platformIdx('b', '1')]!.complexIdx,
      fromPlatformIdx: net.platformIdx('b', '1'),
      toPlatformIdx: net.platformIdx('b', '2'),
      profile: sprint,
      at: net.time('08:59'),
      inboundTripIdx: net.tripIdx('IC 10'),
      onwardTripIdx: net.tripIdx('IC 30'),
    };
    const movement = 20 / 4.5 + 30 / 4.5;
    const e = models.aggressive.estimate(ctx)!;
    // Walking now (peak) takes movement + 120 s; waiting 60 s for 09:00 takes movement + 60 s.
    expect(e.seconds).toBeCloseTo(5 + 60 + movement, 9);
    expect(e.breakdown.calibration).toBeCloseTo(60, 9);
    expect(e.assumptions.some((a) => a.includes('waiting until 09:00'))).toBe(true);
    expect(models.aggressive.neededSeconds(ctx)).toBeCloseTo(e.seconds, 9);
    // Ready times never go backwards when arriving later (FIFO).
    let previousReady = -Infinity;
    for (let at = net.time('08:57'); at <= net.time('09:02'); at += 15) {
      const ready = at + models.aggressive.neededSeconds({ ...ctx, at })!;
      expect(ready).toBeGreaterThanOrEqual(previousReady - 1e-9);
      previousReady = ready;
    }
    // The required pace accounts for the wait (all else as modelled).
    expect(models.aggressive.requiredPaceMps(ctx, 135)).not.toBeNull();
  });

  it('takes calibration from the transfer models only (no separate engine argument)', () => {
    const net = line(true);
    const snap = net.snapshot;
    const engine = new SprinterEngine(
      snap,
      createTransferModels(snap, net.stations, PEAK_SLOWER),
      createRiskModel(snap),
    );
    const r = engine.search(q(net, 'o', 'd', '08:25', { profile: sprint }));
    expect([...r.baseline, ...r.aggressive].map((it) => it.arrival)).toContain(net.time('09:30'));
  });
});

describe('round 2, finding 2: baseline risk does not depend on the whistle switch', () => {
  // Relaxed, 185 s available, NS default 180 s: official; relaxed with the lead needs ~190 s.
  const net = network()
    .station('a', 'A', ['1'])
    .station('b', 'B', ['1', '2'])
    .station('c', 'C', ['1'])
    .trip('IC 100', [
      ['a', '1', '10:00'],
      ['b', '1', '10:10'],
    ])
    .trip('IC 200', [
      ['b', '2', '10:13:05'],
      ['c', '1', '10:30'],
    ])
    .walk('b', '1', '2', {
      horizontal_m: 105,
      stairs_up_rise_m: 6,
      stairs_down_rise_m: 6,
      geometry: 'osm',
    })
    .build();

  it('gives the same baseline risk with the switch off or on (reviewer e1)', () => {
    const engine = engineFor(net, PUNCTUAL);
    const risks = [false, true].map((respect) => {
      const profile = { ...DEFAULT_PROFILES.relaxed, respectDoorCloseLead: respect };
      const leg = transfers(engine.search(q(net, 'a', 'c', '09:55', { profile })).baseline[0]!)[0]!;
      return { risk: leg.risk, pace: leg.requiredPaceMps };
    });
    expect(risks[0]).toEqual(risks[1]);
    expect(risks[0]!.risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(risks[0]!.risk.drivers[0]!.detail).toBe(
      "meets NS's change time (180 s), but your profile needs 190 s for the 185 s available",
    );
  });
});

describe('round 2, finding 3: explainTransfer with an earlier train of the same line', () => {
  it('reports dominated-by IC 1 > IC 10 > IC 30, not "cannot be reached" (reviewer e2b)', () => {
    const net = line(true, '09:05');
    const engine = engineFor(net);
    const query = q(net, 'o', 'd', '08:25', { profile: DEFAULT_PROFILES.sprint });
    const d = engine.explainTransfer(query, {
      complexId: 'stoparea:b',
      arriveTripId: tripId(net, 'IC 20'),
      departTripId: tripId(net, 'IC 30'),
    });
    expect(d.kind).toBe('dominated-by');
    expect(d.kind === 'dominated-by' && trains(d.itinerary)).toEqual(['IC 1', 'IC 10', 'IC 30']);
  });
});

describe("round 2, finding 4: no whistle warning on a change that meets NS's time", () => {
  it('warns only on tight changes (reviewer e4)', () => {
    const net = network()
      .station('o', 'O', ['1'])
      .station('s', 'S', ['1', '2'])
      .station('m', 'M', ['1', '2'])
      .station('d', 'D', ['1'])
      .trip('IC 1', [
        ['o', '1', '08:00'],
        ['s', '1', '08:10'],
      ])
      .trip('IC 2', [
        ['s', '2', '08:11'],
        ['m', '1', '08:20'],
      ])
      .trip('IC 3', [
        ['m', '2', '08:23:05'],
        ['d', '1', '08:40'],
      ])
      .trip('IC 4', [
        ['s', '2', '08:31'],
        ['m', '1', '08:40'],
      ])
      .trip('IC 5', [
        ['m', '2', '08:50'],
        ['d', '1', '09:10'],
      ])
      .walk('s', '1', '2', { horizontal_m: 30, geometry: 'osm' })
      .walk('m', '1', '2', { horizontal_m: 489, geometry: 'osm' })
      .build();
    const r = engineFor(net, PUNCTUAL).search(q(net, 'o', 'd', '07:55'));
    const it = r.aggressive.find((x) => trains(x).join() === 'IC 1,IC 2,IC 3')!;
    const [, second] = transfers(it);
    // 185 s available, NS needs 180 s: official, so boarded before the whistle by definition,
    // even though the personal estimate leaves only 15 s.
    expect(second!.tight).toBe(false);
    expect(second!.slackS).toBeLessThan(20);
    expect(second!.risk.drivers.map((d) => d.kind)).not.toContain('boards-after-whistle');
    // Live mode judges with your own estimate, which every leg carries.
    expect(second!.personalNeeded?.seconds).toBeCloseTo(8 + 20 / 3.2 + 489 / 3.2 + 3, 9);
  });
});

describe('round 2, finding 5: a validated profile cannot be changed to skip the checks', () => {
  const net = network()
    .station('a', 'A', ['1'])
    .station('b', 'B', ['1', '2'])
    .station('c', 'C', ['1'])
    .trip('IC 100', [
      ['a', '1', '10:00'],
      ['b', '1', '10:10'],
    ])
    .trip('IC 200', [
      ['b', '2', '10:10:25'],
      ['c', '1', '10:30'],
    ])
    .walk('b', '1', '2', { horizontal_m: 5, geometry: 'osm' })
    .build();

  it('freezes the profile it validated; a mutation is refused (reviewer e6)', () => {
    const profile: MobilityProfile = { ...DEFAULT_PROFILES.sprint, respectDoorCloseLead: true };
    engineFor(net).search(q(net, 'a', 'c', '09:55', { profile }));
    expect(Object.isFrozen(profile)).toBe(true);
    expect(() => {
      (profile as { personalReserveS: number }).personalReserveS = -100;
    }).toThrow(TypeError);
    expect(profile.personalReserveS).toBe(0);
    // A fresh object with bad values is checked again.
    expect(() =>
      engineFor(net).search(
        q(net, 'a', 'c', '09:55', { profile: { ...profile, personalReserveS: -100 } }),
      ),
    ).toThrow(TransferInputError);
  });

  it('keeps alight + door lead + reserve under extreme calibration', () => {
    const calibration: CalibrationState = {
      version: 1,
      personal: { sprint: { alpha: 1e-9, n: 50 } } as CalibrationState['personal'],
      pairs: { 'stoparea:b|b-1|b-2|weekday-offpeak': { betaS: -1e9, sigmaS: 5, n: 50 } },
    };
    const profile = { ...DEFAULT_PROFILES.sprint, respectDoorCloseLead: true };
    const r = engineFor(net, undefined, calibration).search(q(net, 'a', 'c', '09:55', { profile }));
    // 25 s available, but getting off (5 s) + the door lead (20 s) + reserve (0 s) is all there is.
    for (const it of [...r.baseline, ...r.aggressive]) {
      for (const leg of transfers(it)) {
        expect(leg.needed.seconds).toBeGreaterThanOrEqual(25 - 1e-9);
      }
    }
  });
});

describe('round 2, finding 6: the rule horizon on a line with several trains', () => {
  it('tries a close later train for its designated connection, not one far behind', () => {
    // Line p → s → t run by SPR 2, SPR 3 (one minute later) and SPR 9 (15 minutes later). SPR 3
    // and SPR 9 have designated connections at t; only SPR 3's can matter.
    const net = network()
      .station('o', 'O', ['1'])
      .station('p', 'P', ['1', '2'])
      .station('s', 'S', ['1'])
      .station('t', 'T', ['1', '2'])
      .station('d', 'D', ['1'])
      .trip('IC 1', [
        ['o', '1', '07:50'],
        ['p', '1', '08:00'],
      ])
      .trip('SPR 2', [
        ['p', '2', '08:05'],
        ['s', '1', '08:15'],
        ['t', '1', '08:25'],
      ])
      .trip('SPR 3', [
        ['p', '2', '08:06'],
        ['s', '1', '08:16'],
        ['t', '1', '08:26'],
      ])
      .trip('SPR 9', [
        ['p', '2', '08:20'],
        ['s', '1', '08:30'],
        ['t', '1', '08:40'],
      ])
      .trip('IC 4', [
        ['t', '2', '08:26:30'],
        ['d', '1', '08:50'],
      ])
      .trip('IC 8', [
        ['t', '2', '08:41'],
        ['d', '1', '09:05'],
      ])
      .rule('t', '1', '2', 0, { fromTrip: 'SPR 3', toTrip: 'IC 4' })
      .rule('t', '1', '2', 0, { fromTrip: 'SPR 9', toTrip: 'IC 8' })
      .build();
    const r = engineFor(net).search(
      q(net, 'o', 'd', '07:50', { windowS: 0, profile: DEFAULT_PROFILES.relaxed }),
    );
    expect(r.baseline.map(trains)).toEqual([['IC 1', 'SPR 3', 'IC 4']]);
  });
});
