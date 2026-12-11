/**
 * Regression tests for the independent engine review (Phase 3). Each `describe` is one finding;
 * the networks are the reviewer's reproductions or the smallest ones that show the problem.
 */
import { describe, expect, it } from 'vitest';
import type { DelayModel, RealtimeOverlay, StopUpdate } from '@sprinter/contracts';
import type { CalibrationState, Itinerary, Query, TransferLeg } from './contracts.ts';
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
  it.legs.flatMap((l) => (l.kind === 'ride' ? [l.trainNumber] : []));
const transfers = (it: Itinerary) => it.legs.filter((l): l is TransferLeg => l.kind === 'transfer');
const stop = (seq: number, over: Partial<StopUpdate> = {}): StopUpdate => ({
  seq,
  arrival_delay_s: null,
  departure_delay_s: null,
  actual_platform_code: null,
  skipped: false,
  ...over,
});
const overlayOf = (trips: RealtimeOverlay['trips'], asOf: number): RealtimeOverlay => ({
  format_version: 1,
  as_of: asOf,
  snapshot_id: 'dsl',
  sources: [],
  trips,
});

/** All arrivals on time or one minute late. */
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

describe('finding 1: calibration and profiles never undercut alight + door lead + reserve', () => {
  // Sprint, 1a → 1b (one physical platform), 15 s available: alight 5 + door lead 20 > 15.
  const net = network()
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
    .build();
  const query = q(net, 'o', 'd', '07:55', { windowS: 600, profile: DEFAULT_PROFILES.sprint });

  it('a strongly negative calibration cannot plan boarding after the whistle (reviewer E2)', () => {
    const withWhistle = {
      ...query,
      profile: { ...DEFAULT_PROFILES.sprint, respectDoorCloseLead: true },
    };
    const calibration: CalibrationState = {
      version: 1,
      personal: { sprint: { alpha: 1, n: 12 } } as CalibrationState['personal'],
      pairs: { 'stoparea:s|s-1a|s-1b|weekday-peak': { betaS: -25, sigmaS: 5, n: 12 } },
    };
    const r = engineFor(net, undefined, calibration).search(withWhistle);
    expect([...r.baseline, ...r.aggressive]).toEqual([]);
    const d = engineFor(net, undefined, calibration).explainTransfer(withWhistle, {
      complexId: 'stoparea:s',
      arriveTripId: tripId(net, 'SPR 1'),
      departTripId: tripId(net, 'SPR 2'),
    });
    expect(d.kind).toBe('infeasible');
    if (d.kind === 'infeasible') {
      expect(d.needed.seconds).toBeCloseTo(5 + 20 + 0, 9);
      expect(d.needed.breakdown.doorLead).toBe(20);
    }
  });

  it('a negative reserve is refused loudly instead of planned (reviewer E2)', () => {
    const bad = { ...DEFAULT_PROFILES.sprint, personalReserveS: -20 };
    expect(() => engineFor(net).search({ ...query, profile: bad })).toThrow(TransferInputError);
  });
});

describe('finding 3: an earlier arrival does not hide a trip-specific official rule', () => {
  it('keeps a designated connection on a later-arriving train (reviewer E1)', () => {
    const net = network()
      .station('a', 'A', ['1'])
      .station('b', 'B', ['1', '2'])
      .station('c', 'C', ['1'])
      .trip('SPR 4001', [
        ['a', '1', '08:00'],
        ['b', '1', '08:22'],
      ])
      .trip('IC 3001', [
        ['a', '1', '08:02'],
        ['b', '1', '08:20'],
      ])
      .trip('IC 2001', [
        ['b', '2', '08:22:30'],
        ['c', '1', '08:40'],
      ])
      .rule('b', '1', '2', 0, { fromTrip: 'SPR 4001', toTrip: 'IC 2001' })
      .build();
    for (const profile of [DEFAULT_PROFILES.relaxed, DEFAULT_PROFILES.sprint]) {
      const query = q(net, 'a', 'c', '07:55', { profile, maxTransfers: 2 });
      const engine = engineFor(net);
      expect(engine.search(query).baseline.map(trains)).toEqual([['4001', '2001']]);
      expect(
        engine.explainTransfer(query, {
          complexId: 'stoparea:b',
          arriveTripId: tripId(net, 'SPR 4001'),
          departTripId: tripId(net, 'IC 2001'),
        }).kind,
      ).toBe('found');
    }
  });

  it('keeps pass 2 at least as good as pass 1 with designated connections (reviewer E1b)', () => {
    const net = network()
      .station('o', 'O', ['1'])
      .station('m', 'M', ['1', '2'])
      .station('b', 'B', ['1', '2'])
      .station('c', 'C', ['1'])
      .trip('SPR 1', [
        ['o', '1', '08:00'],
        ['m', '1', '08:10'],
      ])
      .trip('IC 2', [
        ['m', '2', '08:11:40'],
        ['b', '1', '08:20'],
      ])
      .trip('SPR 3', [
        ['m', '2', '08:10:20'],
        ['b', '1', '08:22'],
      ])
      .trip('IC 4', [
        ['b', '2', '08:22:30'],
        ['c', '1', '08:40'],
      ])
      .walk('m', '1', '2', { horizontal_m: 10, geometry: 'osm' })
      .rule('m', '1', '2', 0, { fromTrip: 'SPR 1', toTrip: 'SPR 3' })
      .rule('b', '1', '2', 0, { fromTrip: 'SPR 3', toTrip: 'IC 4' })
      .build();
    const plan = engineFor(net).plan(
      q(net, 'o', 'c', '07:55', {
        windowS: 600,
        profile: DEFAULT_PROFILES.relaxed,
        maxTransfers: 2,
      }),
    );
    expect(plan.pass1.map((j) => [j.dep, j.arr])).toEqual([[net.time('08:00'), net.time('08:40')]]);
    expect(Math.min(...plan.pass2.map((j) => j.arr))).toBeLessThanOrEqual(net.time('08:40'));
  });

  it('boards a later train of the same line for its designated connection further along', () => {
    // SPR 2 and SPR 3 run the same line one minute apart; only SPR 3 has the designated
    // connection to IC 4 at s (one minute, where the general rule needs three).
    const net = network()
      .station('o', 'O', ['1'])
      .station('p', 'P', ['1', '2'])
      .station('s', 'S', ['1', '2'])
      .station('d', 'D', ['1'])
      .trip('IC 1', [
        ['o', '1', '07:50'],
        ['p', '1', '08:00'],
      ])
      .trip('SPR 2', [
        ['p', '2', '08:05'],
        ['s', '1', '08:28'],
      ])
      .trip('SPR 3', [
        ['p', '2', '08:06'],
        ['s', '1', '08:29'],
      ])
      .trip('IC 4', [
        ['s', '2', '08:30'],
        ['d', '1', '08:50'],
      ])
      .rule('s', '1', '2', 0, { fromTrip: 'SPR 3', toTrip: 'IC 4' })
      .build();
    const r = engineFor(net).search(
      q(net, 'o', 'd', '07:50', { windowS: 0, profile: DEFAULT_PROFILES.relaxed }),
    );
    expect(r.baseline.map(trains)).toEqual([['1', '3', '4']]);
  });

  it('tries every later train of the line whose designated connection could still matter', () => {
    // SPR 3 and SPR 5 both have a designated connection to IC 4; either gets you there.
    const net = network()
      .station('o', 'O', ['1'])
      .station('p', 'P', ['1', '2'])
      .station('s', 'S', ['1', '2'])
      .station('d', 'D', ['1'])
      .trip('IC 1', [
        ['o', '1', '07:50'],
        ['p', '1', '08:00'],
      ])
      .trip('SPR 2', [
        ['p', '2', '08:05'],
        ['s', '1', '08:28'],
      ])
      .trip('SPR 3', [
        ['p', '2', '08:06'],
        ['s', '1', '08:29'],
      ])
      .trip('SPR 5', [
        ['p', '2', '08:06:30'],
        ['s', '1', '08:29:30'],
      ])
      .trip('IC 4', [
        ['s', '2', '08:30'],
        ['d', '1', '08:50'],
      ])
      .rule('s', '1', '2', 0, { fromTrip: 'SPR 3', toTrip: 'IC 4' })
      .rule('s', '1', '2', 0, { fromTrip: 'SPR 5', toTrip: 'IC 4' })
      .build();
    const r = engineFor(net).search(
      q(net, 'o', 'd', '07:50', { windowS: 0, profile: DEFAULT_PROFILES.relaxed }),
    );
    expect(r.baseline.map((it) => it.arrival)).toEqual([net.time('08:50')]);
  });

  it('does not let a train whose change is forbidden hide a later one that may change', () => {
    // SPR 2 arrives first, but NS forbids its change to IC 4 (type 3); SPR 3 may change.
    const net = network()
      .station('o', 'O', ['1'])
      .station('p', 'P', ['1', '2'])
      .station('s', 'S', ['1', '2'])
      .station('d', 'D', ['1'])
      .trip('IC 1', [
        ['o', '1', '07:50'],
        ['p', '1', '08:00'],
      ])
      .trip('SPR 2', [
        ['p', '2', '08:05'],
        ['s', '1', '08:25'],
      ])
      .trip('SPR 3', [
        ['p', '2', '08:06'],
        ['s', '1', '08:26'],
      ])
      .trip('IC 4', [
        ['s', '2', '08:30'],
        ['d', '1', '08:50'],
      ])
      .rule('s', '1', '2', 3, { fromTrip: 'SPR 2', toTrip: 'IC 4' })
      .build();
    const r = engineFor(net).search(
      q(net, 'o', 'd', '07:50', { windowS: 0, profile: DEFAULT_PROFILES.relaxed }),
    );
    expect(r.baseline.map(trains)).toEqual([['1', '3', '4']]);
  });
});

describe('finding 4: realtime skipped stops and boarding restrictions keep FIFO', () => {
  it('a skipped stop on an earlier train does not hide the next train of the line (reviewer E3)', () => {
    const net = network()
      .station('o', 'O', ['1'])
      .station('t', 'T', ['1', '2'])
      .station('d', 'D', ['1'])
      .station('e', 'E', ['1'])
      .trip('SPR 10', [
        ['o', '1', '08:00'],
        ['t', '1', '08:10'],
      ])
      .trip('SPR 20', [
        ['t', '2', '08:15'],
        ['d', '1', '08:25', '08:26'],
        ['e', '1', '08:35'],
      ])
      .trip('SPR 30', [
        ['t', '2', '08:30'],
        ['d', '1', '08:40', '08:41'],
        ['e', '1', '08:50'],
      ])
      .build();
    const overlay = overlayOf(
      [{ trip_id: tripId(net, 'SPR 20'), cancelled: false, stops: [stop(2, { skipped: true })] }],
      net.time('07:50'),
    );
    const query = q(net, 'o', 'd', '07:55', { windowS: 600, profile: DEFAULT_PROFILES.relaxed });
    const engine = engineFor(net);
    expect(engine.search(query).baseline.map((it) => it.arrival)).toEqual([net.time('08:25')]);
    expect(engine.search(query, overlay).baseline.map((it) => [trains(it), it.arrival])).toEqual([
      [['10', '30'], net.time('08:40')],
    ]);
  });

  it('a set-down-only stop in the plan does the same (after a transfer)', () => {
    // From IC 1 you change at p to the line p → d → e. SPR 20 may not set down at d.
    const net = network()
      .station('o', 'O', ['1'])
      .station('p', 'P', ['1', '2'])
      .station('d', 'D', ['1'])
      .station('e', 'E', ['1'])
      .trip('IC 1', [
        ['o', '1', '07:50'],
        ['p', '1', '08:00'],
      ])
      .trip('SPR 20', [
        ['p', '2', '08:15'],
        ['d', '1', '08:25', '08:26'],
        ['e', '1', '08:35'],
      ])
      .trip('SPR 30', [
        ['p', '2', '08:30'],
        ['d', '1', '08:40', '08:41'],
        ['e', '1', '08:50'],
      ])
      .build();
    const at = net.snapshot.trips[net.tripIdx('SPR 20')]!.firstEvent + 1;
    const e = net.snapshot.events;
    const snapshot = {
      ...net.snapshot,
      events: { ...e, dropOff: e.dropOff.map((v, i) => (i === at ? 1 : v)) },
    };
    const engine = new SprinterEngine(
      snapshot,
      createTransferModels(snapshot),
      createRiskModel(snapshot),
    );
    const r = engine.search(q(net, 'o', 'd', '07:50', { windowS: 0 }));
    expect(r.baseline.map(trains)).toEqual([['1', '30']]);
  });
});

describe('finding 5: ticket gates between train and metro (decision M7)', () => {
  it('adds 10 s for the gates on a train → metro transfer', () => {
    const net = network()
      .station('a', 'A', ['1'])
      .station('hub', 'Hub', ['5', null])
      .station('m', 'M', [null], { mode: 'metro' })
      .trip('IC 1', [
        ['a', '1', '07:59'],
        ['hub', '5', '08:03'],
      ])
      .trip(
        'MET 2',
        [
          ['hub', null, '08:06'],
          ['m', null, '08:20'],
        ],
        { mode: 'metro' },
      )
      .build();
    const it = engineFor(net).search(q(net, 'a', 'm', '07:59')).aggressive[0]!;
    const leg = transfers(it)[0]!;
    expect(leg.needed.breakdown.gates).toBe(10);
    // 8 + 20/3.2 + 200/3.2 + 8/0.6 + 8/0.55 + gates 10 + door lead 20 + reserve 3
    // Default profile: no door-close lead (M11).
    expect(leg.needed.seconds).toBeCloseTo(8 + 220 / 3.2 + 8 / 0.6 + 8 / 0.55 + 10 + 3, 9);
  });
});

describe('finding 6: a change only the official rules allow has unknown risk', () => {
  // a → h1 (tight for running) → h2 (designated 60 s connection; running needs ~105 s) → b.
  const net = network()
    .station('a', 'A', ['1'])
    .station('h1', 'H1', ['5', '14'])
    .station('h2', 'H2', ['1', '2'])
    .station('b', 'B', ['1'])
    .trip('IC 1', [
      ['a', '1', '07:59'],
      ['h1', '5', '08:03'],
    ])
    .trip('IC 2', [
      ['h1', '14', '08:05'],
      ['h2', '1', '08:20'],
    ])
    .trip('IC 3', [
      ['h2', '2', '08:21'],
      ['b', '1', '08:40'],
    ])
    .trip('IC 7', [
      ['a', '1', '08:10'],
      ['h1', '5', '08:14'],
    ])
    .trip('IC 5', [
      ['h1', '14', '08:20'],
      ['h2', '1', '08:35'],
    ])
    .trip('IC 6', [
      ['h2', '2', '08:40'],
      ['b', '1', '09:00'],
    ])
    .walk('h1', '5', '14', {
      horizontal_m: 150,
      stairs_down_rise_m: 6,
      stairs_up_rise_m: 6,
      geometry: 'osm',
    })
    .walk('h2', '1', '2', {
      horizontal_m: 150,
      stairs_down_rise_m: 6,
      stairs_up_rise_m: 6,
      geometry: 'osm',
    })
    .rule('h2', '1', '2', 0, { fromTrip: 'IC 2', toTrip: 'IC 3' })
    .build();

  it('marks the official-only change unknown, with a driver, and makes the bet unknown', () => {
    const r = engineFor(net, PUNCTUAL).search(q(net, 'a', 'b', '07:59'));
    const it = r.aggressive.find((x) => trains(x).join() === '1,2,3')!;
    const [tight, official] = transfers(it);
    expect(tight!.tight).toBe(true);
    expect(tight!.risk.pMake).not.toBeNull();
    expect(official!.tight).toBe(false);
    expect(official!.risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(official!.risk.drivers[0]?.kind).toBe('official-only');
    expect(official!.fallback).not.toBeNull();
    expect(it.bet).toMatchObject({ pMake: null, expectedSavingS: null });
  });

  it('flags a baseline change that only the official rules allow for this profile', () => {
    // A designated 2-minute connection: official (type 0), but relaxed needs about 225 s.
    const hub = network()
      .station('a', 'A', ['1'])
      .station('hub', 'Hub', ['5', '14'])
      .station('b', 'B', ['1'])
      .trip('IC 1', [
        ['a', '1', '07:59'],
        ['hub', '5', '08:03'],
      ])
      .trip('IC 2', [
        ['hub', '14', '08:05'],
        ['b', '1', '08:40'],
      ])
      .rule('hub', '5', '14', 0, { fromTrip: 'IC 1', toTrip: 'IC 2' })
      .build();
    const r = engineFor(hub, PUNCTUAL).search(
      q(hub, 'a', 'b', '07:59', { profile: DEFAULT_PROFILES.relaxed }),
    );
    const leg = transfers(r.baseline[0]!)[0]!;
    expect(leg).toMatchObject({ tight: false, conservativeNeededS: 0 });
    expect(leg.risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(leg.risk.drivers[0]).toMatchObject({
      kind: 'official-only',
      detail: expect.stringContaining(
        'allowed by an NS-designated connection, but your profile needs 225 s for the 120 s available',
      ),
    });
  });
});

describe('finding 7: a journey leaving inside the window is never lost to one leaving after it', () => {
  it('keeps SPR 1 (08:50 → 10:00) although IC 2 (09:10 → 10:00) leaves later (reviewer E5)', () => {
    const net = network()
      .station('o', 'O', ['1'])
      .station('d', 'D', ['1', '2'])
      .trip('IC 2', [
        ['o', '1', '09:10'],
        ['d', '2', '10:00'],
      ])
      .trip('SPR 1', [
        ['o', '1', '08:50'],
        ['d', '1', '10:00'],
      ])
      .build();
    const r = engineFor(net).search(
      q(net, 'o', 'd', '08:00', { profile: DEFAULT_PROFILES.relaxed }),
    );
    expect(r.baseline.map((it) => [trains(it), it.departure, it.arrival])).toEqual([
      [['1'], net.time('08:50'), net.time('10:00')],
    ]);
  });
});

describe('finding 8: realtime is "known" only when it covers the arrival and is fresh', () => {
  const net = network()
    .station('a', 'A', ['1'])
    .station('hub', 'Hub', ['5', '5a', '14'])
    .station('b', 'B', ['1'])
    .trip('IC 1', [
      ['a', '1', '07:59'],
      ['hub', '5', '08:03'],
      ['b', '1', '08:50'],
    ])
    .trip('IC 2', [
      ['hub', '14', '08:05'],
      ['b', '1', '08:40'],
    ])
    .walk('hub', '5', '14', {
      horizontal_m: 150,
      stairs_down_rise_m: 6,
      stairs_up_rise_m: 6,
      geometry: 'osm',
    })
    .build();
  const query = q(net, 'a', 'b', '07:59', { windowS: 0 });
  const tightLeg = (overlay?: RealtimeOverlay) =>
    transfers(engineFor(net, PUNCTUAL).search(query, overlay).aggressive[0]!)[0]!;

  it('uses history when the update only covers later stops', () => {
    const later = overlayOf(
      [
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [stop(3, { arrival_delay_s: 0 })],
        },
      ],
      net.time('07:59'),
    );
    expect(tightLeg(later).risk.pMake).toBeCloseTo(tightLeg().risk.pMake!, 12);
  });

  it('uses the realtime delay when an earlier stop covers the arrival, and history when stale', () => {
    const covering = (asOf: number) =>
      overlayOf(
        [
          {
            trip_id: tripId(net, 'IC 1'),
            cancelled: false,
            stops: [stop(1, { departure_delay_s: 0 })],
          },
        ],
        asOf,
      );
    const fresh = tightLeg(covering(net.time('07:59') - 30)).risk;
    expect(fresh.drivers[0]?.kind).toBe('model-uncertainty');
    expect(fresh.pMake).not.toBeCloseTo(tightLeg().risk.pMake!, 6);
    const stale = tightLeg(covering(net.time('07:59') - 61)).risk;
    expect(stale.pMake).toBeCloseTo(tightLeg().risk.pMake!, 12);
    expect(stale.drivers.map((d) => d.kind)).toContain('realtime-stale');
  });

  it('keeps "platform not confirmed" when live data cannot resolve the platform code', () => {
    const unknownCode = overlayOf(
      [
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [stop(2, { arrival_delay_s: 0 })],
        },
        {
          trip_id: tripId(net, 'IC 2'),
          cancelled: false,
          stops: [stop(1, { actual_platform_code: '99' })],
        },
      ],
      net.time('07:59'),
    );
    const leg = tightLeg(unknownCode);
    expect(leg.to.confirmed).toBe(false);
    expect(leg.risk.drivers.map((d) => d.kind)).toContain('platform-not-confirmed');
  });

  it('never silently picks one of two platforms with the same code', () => {
    // Two rail platforms coded '7' in one complex (merged stop areas): ambiguous.
    const twins = network()
      .station('a', 'A', ['1'])
      .station('hub', 'Hub', ['5', '14', '7'])
      .station('b', 'B', ['1'])
      .trip('IC 1', [
        ['a', '1', '07:59'],
        ['hub', '5', '08:03'],
      ])
      .trip('IC 2', [
        ['hub', '14', '08:05'],
        ['b', '1', '08:40'],
      ])
      .build();
    const snapshot = {
      ...twins.snapshot,
      platforms: [
        ...twins.snapshot.platforms,
        { ...twins.snapshot.platforms[3]!, id: 'hub-7-bis' },
      ],
    };
    const engine = new SprinterEngine(
      snapshot,
      createTransferModels(snapshot),
      createRiskModel(snapshot),
    );
    const overlay = overlayOf(
      [
        {
          trip_id: tripId(twins, 'IC 2'),
          cancelled: false,
          stops: [stop(1, { actual_platform_code: '7' })],
        },
        {
          trip_id: tripId(twins, 'IC 1'),
          cancelled: false,
          stops: [stop(2, { actual_platform_code: '5' })],
        },
      ],
      twins.time('07:59'),
    );
    const leg = transfers(engine.search(q(twins, 'a', 'b', '07:59'), overlay).aggressive[0]!)[0]!;
    expect(leg.to).toEqual({
      plannedIdx: twins.platformIdx('hub', '14'),
      actualIdx: null,
      confirmed: false,
    });
    // Its own code always resolves to the planned platform.
    expect(leg.from).toEqual({
      plannedIdx: twins.platformIdx('hub', '5'),
      actualIdx: twins.platformIdx('hub', '5'),
      confirmed: true,
    });
  });
});
