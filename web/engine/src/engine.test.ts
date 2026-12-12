import { describe, expect, it } from 'vitest';
import type { DelayModel, StationArtefact } from '@sprinter/contracts';
import type {
  CalibrationState,
  Itinerary,
  MobilityProfile,
  Query,
  TransferContext,
  TransferLeg,
  TransferModels,
} from './contracts.ts';
import { betOf, createEngine, rank, SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createRiskModel } from './risk/index.ts';
import { network, type BuiltNetwork } from './testing/dsl.ts';
import { createTransferModels } from './transfer/index.ts';

const running = DEFAULT_PROFILES.running;

interface Options {
  readonly stations?: ReadonlyMap<string, StationArtefact>;
  readonly delayModel?: DelayModel;
  readonly calibration?: CalibrationState;
  readonly snapshot?: BuiltNetwork['snapshot'];
}

function engineFor(net: BuiltNetwork, o: Options = {}): SprinterEngine {
  const snapshot = o.snapshot ?? net.snapshot;
  return new SprinterEngine(
    snapshot,
    createTransferModels(snapshot, o.stations ?? net.stations, o.calibration),
    createRiskModel(snapshot, o.delayModel, o.calibration),
  );
}

function query(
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
    profile: running,
    maxTransfers: 4,
    ...over,
  };
}

function expected(net: BuiltNetwork, at: string, inbound: string, onward: string) {
  return {
    complexId: `stoparea:${at}`,
    arriveTripId: net.snapshot.trips[net.tripIdx(inbound)]!.id,
    departTripId: net.snapshot.trips[net.tripIdx(onward)]!.id,
  };
}

const transfers = (it: Itinerary) => it.legs.filter((l): l is TransferLeg => l.kind === 'transfer');
const trains = (it: Itinerary) =>
  it.legs.flatMap((l) => (l.kind === 'ride' ? [l.trainNumber] : []));

/**
 * a ──IC 1 07:59──▶ hub 5 08:03 ──▶ c          hub 14 08:05 ──IC 2──▶ b 08:40 (tight: 2 min)
 * a ──IC 4 08:10──▶ hub 5 08:14 ──▶ c          hub 14 08:20 ──IC 3──▶ b 08:55 (baseline)
 */
function hub() {
  return network()
    .station('a', 'A', ['1'])
    .station('hub', 'Hub', ['5', '5a', '14'])
    .station('b', 'B', ['1'])
    .station('c', 'C', ['1'])
    .trip('IC 1', [
      ['a', '1', '07:59'],
      ['hub', '5', '08:03'],
      ['c', '1', '08:30'],
    ])
    .trip('IC 2', [
      ['hub', '14', '08:05'],
      ['b', '1', '08:40'],
    ])
    .trip('IC 3', [
      ['hub', '14', '08:20'],
      ['b', '1', '08:55'],
    ])
    .trip('IC 4', [
      ['a', '1', '08:10'],
      ['hub', '5', '08:14'],
      ['c', '1', '08:40'],
    ]);
}

// Running, default profile: no door-close lead (decision M11).
const HEURISTIC_RUNNING_S = 8 + 20 / 3.2 + 150 / 3.2 + 6 / 0.6 + 6 / 0.55 + 3;

describe('search: two passes and the diff', () => {
  const net = hub().build();
  const engine = engineFor(net);
  const result = engine.search(query(net, 'a', 'b', '07:59'));

  it('returns the official-style baseline', () => {
    expect(result.baseline.map((b) => [b.departure, b.arrival, b.transfers])).toEqual([
      [net.time('08:10'), net.time('08:55'), 1],
    ]);
    const leg = transfers(result.baseline[0]!)[0]!;
    expect(leg).toMatchObject({
      availableS: 360,
      conservativeNeededS: 180,
      slackS: 180,
      tight: false,
    });
    expect(leg.needed.breakdown.reserve).toBe(180);
    expect(leg.fallback).toBeNull();
    expect(result.baseline[0]).toMatchObject({
      kind: 'baseline',
      label: 'baseline',
      savingS: null,
      bet: null,
    });
  });

  it('offers the tight connection as a labelled bet with its fallback', () => {
    expect(result.aggressive).toHaveLength(1);
    const it = result.aggressive[0]!;
    expect(it).toMatchObject({
      kind: 'aggressive',
      label: 'sprinter-estimate',
      departure: net.time('07:59'),
      arrival: net.time('08:40'),
      transfers: 1,
      worstSlackBand: 2,
      savingS: 900,
    });
    expect(trains(it)).toEqual(['1', '2']);
    const leg = transfers(it)[0]!;
    expect(leg.availableS).toBe(120);
    expect(leg.needed.seconds).toBeCloseTo(HEURISTIC_RUNNING_S, 9);
    expect(leg.slackS).toBeCloseTo(120 - HEURISTIC_RUNNING_S, 9);
    expect(leg).toMatchObject({ conservativeNeededS: 180, tight: true });
    expect(leg.requiredPaceMps).toBeCloseTo(170 / (120 - 8 - 3 - (6 / 0.6 + 6 / 0.55)), 9);
    // Honest risk: no delay model and estimated geometry.
    expect(leg.risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(leg.risk.drivers.map((d) => d.kind)).toEqual([
      'no-delay-history',
      'heuristic-geometry',
      'platform-not-confirmed',
    ]);
    // Fallback (conservative): IC 3 at 08:20, arriving 08:55 like the baseline: a free bet.
    expect(leg.fallback).toMatchObject({
      arrival: net.time('08:55'),
      costVsPlanS: 900,
      costVsBaselineS: 0,
      itinerary: {
        departure: net.time('08:20'),
        arrival: net.time('08:55'),
        transfers: 0,
        trainNumbers: ['3'],
      },
    });
    expect(it.bet).toEqual({
      pMake: null,
      savingIfMadeS: 900,
      costIfMissedVsBaselineS: 0,
      expectedSavingS: null,
      freeBet: true,
    });
    expect(result.diagnostics.runs).toBeGreaterThan(2);
    expect(result.diagnostics.labels).toBeGreaterThan(0);
  });

  it('keeps pass 2 at least as good as pass 1', () => {
    const plan = engine.plan(query(net, 'a', 'b', '07:59'));
    expect(Math.min(...plan.pass2.map((j) => j.arr))).toBeLessThanOrEqual(
      Math.min(...plan.pass1.map((j) => j.arr)),
    );
  });

  it('is pure: the same query gives the same answer', () => {
    expect(engine.search(query(net, 'a', 'b', '07:59'))).toEqual(result);
  });

  it('rejects unknown stations and answers nothing for from = to', () => {
    expect(() => engine.search(query(net, 'zz', 'b', '07:59'))).toThrow(RangeError);
    expect(engine.search(query(net, 'a', 'a', '07:59'))).toMatchObject({
      baseline: [],
      aggressive: [],
    });
  });

  it('respects the window and a zero window', () => {
    const exact = engine.search(query(net, 'a', 'b', '07:59', { windowS: 0 }));
    expect(exact.aggressive.map((i) => i.departure)).toEqual([net.time('07:59')]);
    // Only 07:59 is considered, so the official option is IC 1 then IC 3.
    expect(exact.baseline.map((b) => trains(b))).toEqual([['1', '3']]);
    expect(exact.aggressive[0]!.savingS).toBe(900);
    const between = engine.search(query(net, 'a', 'b', '08:00', { windowS: 0 }));
    expect([...between.baseline, ...between.aggressive]).toEqual([]);
  });

  it('never calls a ride on the same trip a transfer', () => {
    const direct = engine.search(query(net, 'a', 'c', '07:59'));
    expect(direct.baseline.every((it) => transfers(it).length === 0)).toBe(true);
    expect(direct.baseline.map((it) => trains(it))).toEqual([['1'], ['4']]);
  });

  it('accepts any TransferModels (falls back to estimate())', () => {
    const models = createTransferModels(net.snapshot);
    const plain: TransferModels = {
      conservative: { kind: 'conservative', estimate: (c) => models.conservative.estimate(c) },
      aggressive: { kind: 'aggressive', estimate: (c) => models.aggressive.estimate(c) },
    };
    const viaFactory = createEngine(net.snapshot, plain, createRiskModel(net.snapshot));
    expect(viaFactory.search(query(net, 'a', 'b', '07:59'))).toEqual(result);
  });

  it('refuses to emit a transfer whose estimate disagrees with the search', () => {
    const models = createTransferModels(net.snapshot);
    const lying: TransferModels = {
      conservative: models.conservative,
      aggressive: {
        kind: 'aggressive',
        neededSeconds: (c: TransferContext) => models.aggressive.neededSeconds(c),
        estimate: (c: TransferContext) => {
          const e = models.aggressive.estimate(c);
          return e === null ? null : { ...e, seconds: e.seconds + 1000 };
        },
      } as TransferModels['aggressive'],
    };
    const broken = createEngine(net.snapshot, lying, createRiskModel(net.snapshot));
    expect(() => broken.search(query(net, 'a', 'b', '07:59'))).toThrow(/internal/);
  });
});

describe('bets with known risk', () => {
  const net = hub()
    .walk('hub', '5', '14', {
      horizontal_m: 150,
      stairs_down_rise_m: 6,
      stairs_up_rise_m: 6,
      geometry: 'osm',
    })
    .build();
  // On time or early: every arrival in [-60, 0] s.
  const punctual: DelayModel = {
    format_version: 1,
    built_at: 0,
    source: 'test',
    months: [],
    bin_edges_s: [-300, -60, 0, 60, 7200],
    entries: [
      {
        level: 'global',
        series: null,
        station: null,
        bucket: null,
        n: 100,
        arrival_delay_counts: [0, 100, 0, 0],
        p_platform_change: null,
      },
    ],
  };

  it('gives pMake, band and the expected saving p·saving − (1 − p)·cost', () => {
    const engine = engineFor(net, { delayModel: punctual });
    const it = engine.search(query(net, 'a', 'b', '07:59')).aggressive[0]!;
    const leg = transfers(it)[0]!;
    expect(leg.needed.geometry).toBe('osm');
    expect(leg.risk.pMake).toBeGreaterThan(0.9);
    expect(leg.risk.band).toBe('high');
    const p = leg.risk.pMake!;
    // The fallback arrives with the baseline, so the cost of missing is 0.
    expect(it.bet!.expectedSavingS).toBeCloseTo(p * 900, 9);
    expect(it.bet!.pMake).toBe(p);
  });

  it('hides known options below the profile confidence floor', () => {
    const engine = engineFor(net, { delayModel: punctual });
    // Every sample is a whole minute early (−60 s), so pMake = Φ(75 / 20) ≈ 0.9999: only a
    // floor of 1 hides it.
    const strict: MobilityProfile = { ...running, confidenceFloor: 1 };
    expect(engine.search(query(net, 'a', 'b', '07:59', { profile: strict })).aggressive).toEqual(
      [],
    );
    // Unknown risk is never hidden by a floor (it is listed last instead).
    expect(
      engineFor(net).search(query(net, 'a', 'b', '07:59', { profile: strict })).aggressive,
    ).toHaveLength(1);
  });

  it('explains a bet hidden by the confidence floor with its chance and the floor', () => {
    const engine = engineFor(net, { delayModel: punctual });
    const strict: MobilityProfile = { ...running, confidenceFloor: 1 };
    const q = query(net, 'a', 'b', '07:59', { profile: strict });
    const d = engine.explainTransfer(q, expected(net, 'hub', 'IC 1', 'IC 2'));
    expect(d.kind).toBe('below-confidence-floor');
    if (d.kind !== 'below-confidence-floor') return;
    const shown = engine.search(query(net, 'a', 'b', '07:59')).aggressive[0]!;
    expect(trains(d.itinerary)).toEqual(['1', '2']);
    expect([d.itinerary.kind, d.itinerary.departure, d.itinerary.arrival]).toEqual([
      'aggressive',
      net.time('07:59'),
      net.time('08:40'),
    ]);
    expect(d.pMake).toBe(shown.bet!.pMake);
    expect(d.pMake).toBeLessThan(1);
    expect(d.floor).toBe(1);
  });

  it('uses calibration α for the required pace', () => {
    const calibration: CalibrationState = {
      version: 1,
      personal: { running: { alpha: 0.9, n: 30 } } as CalibrationState['personal'],
      pairs: {},
    };
    const engine = engineFor(net, { calibration });
    const leg = transfers(engine.search(query(net, 'a', 'b', '07:59')).aggressive[0]!)[0]!;
    const vertical = 6 / 0.6 + 6 / 0.55;
    expect(leg.requiredPaceMps).toBeCloseTo((0.9 * 170) / (120 - 8 - 3 - 0.9 * vertical), 9);
  });
});

describe('betOf and rank', () => {
  const leg = (pMake: number | null, fallback: number | null, tight = true) =>
    ({
      kind: 'transfer',
      tight,
      risk: { pMake, band: pMake === null ? 'unknown' : 'high', drivers: [] },
      fallback:
        fallback === null
          ? null
          : { itinerary: null, arrival: fallback, costVsPlanS: null, costVsBaselineS: null },
    }) as unknown as TransferLeg;

  it('chains several tight transfers: E[arrival] = Σ Π p_j (1 − p_i) F_i + Π p · arrival', () => {
    const bet = betOf(1000, [leg(0.8, 1300), leg(1, null, false), leg(0.5, 1500)], 1200)!;
    const expectedArrival = 0.2 * 1300 + 0.8 * 0.5 * 1500 + 0.8 * 0.5 * 1000;
    expect(bet.expectedSavingS).toBeCloseTo(1200 - expectedArrival, 9);
    expect(bet).toMatchObject({
      pMake: 0.4,
      savingIfMadeS: 200,
      costIfMissedVsBaselineS: 300,
      freeBet: false,
    });
  });

  it('is unknown without a probability or without a fallback, and absent without a baseline', () => {
    expect(betOf(1000, [leg(null, 1100)], 1200)).toMatchObject({
      pMake: null,
      expectedSavingS: null,
      freeBet: true,
    });
    expect(betOf(1000, [leg(0.9, null)], 1200)).toMatchObject({
      pMake: 0.9,
      expectedSavingS: null,
      costIfMissedVsBaselineS: null,
      freeBet: false,
    });
    expect(betOf(1000, [leg(0.9, 1100)], null)).toBeNull();
  });

  it('ranks known risk by expected saving, then unknown risk by saving if made', () => {
    const item = (
      name: string,
      p: number | null,
      expectedSavingS: number | null,
      savingS: number | null,
    ) =>
      ({
        name,
        legs: [leg(p, 0)],
        savingS,
        arrival: 0,
        departure: 0,
        bet: savingS === null ? null : { expectedSavingS },
      }) as unknown as Itinerary;
    const ranked = rank(
      [
        item('unknown-small', null, null, 100),
        item('known-low', 0.6, 50, 600),
        item('unknown-big', null, null, 900),
        item('known-high', 0.95, 400, 420),
        item('known-no-fallback', 0.9, null, 300),
        item('no-baseline', null, null, null),
      ],
      null,
    ).map((i) => (i as unknown as { name: string }).name);
    expect(ranked).toEqual([
      'known-high',
      'known-low',
      'known-no-fallback',
      'unknown-big',
      'unknown-small',
      'no-baseline',
    ]);
    expect(rank([item('a', 0.5, 1, 1), item('b', 0.8, 1, 1)], 0.7)).toHaveLength(1);
  });
});

describe('official change rules', () => {
  it('type 0 (designated connection) makes the 2-minute change official', () => {
    const net = hub().rule('hub', '5', '14', 0, { fromTrip: 'IC 1', toTrip: 'IC 2' }).build();
    const engine = engineFor(net);
    const r = engine.search(query(net, 'a', 'b', '07:59'));
    expect(r.baseline.map((b) => trains(b))).toContainEqual(['1', '2']);
    expect(r.aggressive).toEqual([]);
    const leg = transfers(r.baseline.find((b) => trains(b)[0] === '1')!)[0]!;
    expect(leg).toMatchObject({ conservativeNeededS: 0, tight: false, slackS: 120 });
    expect(
      engine.explainTransfer(query(net, 'a', 'b', '07:59'), expected(net, 'hub', 'IC 1', 'IC 2'))
        .kind,
    ).toBe('found');
  });

  it('type 1 (timed) is official and flagged "onward may wait"', () => {
    const net = hub().rule('hub', '5', '14', 1, { fromTrip: 'IC 1', toTrip: 'IC 2' }).build();
    const r = engineFor(net).search(query(net, 'a', 'b', '07:59'));
    const leg = transfers(r.baseline.find((b) => trains(b)[0] === '1')!)[0]!;
    expect(leg.risk.drivers.map((d) => d.kind)).toContain('onward-may-wait');
  });

  it('type 2 sets the official minimum: shorter is tight, longer is official', () => {
    const tight = hub().rule('hub', '5', '14', 2, { minS: 150, fromTrip: 'IC 1' }).build();
    expect(engineFor(tight).search(query(tight, 'a', 'b', '07:59')).aggressive).toHaveLength(1);
    const official = hub().rule('hub', '5', '14', 2, { minS: 100, fromTrip: 'IC 1' }).build();
    const r = engineFor(official).search(query(official, 'a', 'b', '07:59'));
    expect(r.aggressive).toEqual([]);
    expect(transfers(r.baseline.find((b) => trains(b)[0] === '1')!)[0]!.conservativeNeededS).toBe(
      100,
    );
  });

  it('type 3 (not allowed) leaves the change to pass 2, as a bet', () => {
    const net = hub().rule('hub', '5', '14', 3, { fromTrip: 'IC 4', toTrip: 'IC 3' }).build();
    const r = engineFor(net).search(query(net, 'a', 'b', '07:59'));
    // Officially you must take IC 1 at 07:59 and wait for IC 3.
    expect(r.baseline.map((b) => trains(b))).toEqual([['1', '3']]);
    const forbidden = r.aggressive.find((it) => trains(it)[0] === '4')!;
    const leg = transfers(forbidden)[0]!;
    expect(leg).toMatchObject({ conservativeNeededS: null, tight: true });
    expect(leg.risk.drivers.map((d) => d.kind)).toContain('official-change-not-allowed');
    // No baseline leaves at 08:10 or later: there is nothing to compare with.
    expect(forbidden).toMatchObject({ savingS: null, bet: null });
  });

  it('a designated connection with too little time for anyone has no required pace', () => {
    const net = network()
      .station('a', 'A', ['1'])
      .station('hub', 'Hub', ['5', '14'])
      .station('b', 'B', ['1'])
      .trip('IC 1', [
        ['a', '1', '07:59'],
        ['hub', '5', '08:03'],
      ])
      .trip('IC 2', [
        ['hub', '14', '08:03:30'],
        ['b', '1', '08:40'],
      ])
      .rule('hub', '5', '14', 0, { fromTrip: 'IC 1', toTrip: 'IC 2' })
      .build();
    const leg = transfers(engineFor(net).search(query(net, 'a', 'b', '07:59')).baseline[0]!)[0]!;
    expect(leg).toMatchObject({ availableS: 30, requiredPaceMps: null, tight: false });
  });
});

describe('explainTransfer', () => {
  const net = hub().build();
  const engine = engineFor(net);
  const q = query(net, 'a', 'b', '07:59');

  it('finds the expected transfer', () => {
    const d = engine.explainTransfer(q, expected(net, 'hub', 'IC 1', 'IC 2'));
    expect(d.kind).toBe('found');
    expect(d.kind === 'found' && trains(d.itinerary)).toEqual(['1', '2']);
  });

  it('names a trip that is not in the snapshot', () => {
    expect(
      engine.explainTransfer(q, { ...expected(net, 'hub', 'IC 1', 'IC 2'), arriveTripId: 'x@1' }),
    ).toEqual({
      kind: 'trip-not-in-snapshot',
      tripId: 'x@1',
    });
    expect(
      engine.explainTransfer(q, { ...expected(net, 'hub', 'IC 1', 'IC 2'), departTripId: 'y@1' }),
    ).toEqual({
      kind: 'trip-not-in-snapshot',
      tripId: 'y@1',
    });
  });

  it('gives the time breakdown when the transfer is infeasible', () => {
    const d = engine.explainTransfer(
      { ...q, profile: DEFAULT_PROFILES.relaxed },
      expected(net, 'hub', 'IC 1', 'IC 2'),
    );
    expect(d.kind).toBe('infeasible');
    if (d.kind === 'infeasible') {
      expect(d.availableS).toBe(120);
      expect(d.needed.seconds).toBeCloseTo(20 + 20 / 1.3 + 150 / 1.3 + 6 / 0.3 + 6 / 0.25 + 10, 9);
    }
  });

  it('says when the inbound train cannot be reached in the window', () => {
    const d = engine.explainTransfer(
      query(net, 'a', 'b', '08:00'),
      expected(net, 'hub', 'IC 1', 'IC 2'),
    );
    expect(d).toMatchObject({ kind: 'outside-window', detail: expect.stringContaining('train 1') });
  });

  it('says how many transfers it would need', () => {
    expect(
      engine.explainTransfer({ ...q, maxTransfers: 0 }, expected(net, 'hub', 'IC 1', 'IC 2')),
    ).toEqual({
      kind: 'max-transfers',
      needed: 1,
    });
  });

  it('names the itinerary that beats it', () => {
    const better = hub()
      .trip('IC 5', [
        ['a', '1', '07:59'],
        ['b', '1', '08:35'],
      ])
      .build();
    const d = engineFor(better).explainTransfer(
      query(better, 'a', 'b', '07:59'),
      expected(better, 'hub', 'IC 1', 'IC 2'),
    );
    expect(d.kind).toBe('dominated-by');
    expect(d.kind === 'dominated-by' && [d.itinerary.arrival, d.itinerary.transfers]).toEqual([
      better.time('08:35'),
      0,
    ]);
  });

  it('is not hidden by a better journey that leaves after the window (decision 7)', () => {
    // IC 7 leaves a at 08:05, outside a zero window at 07:59, and arrives 08:38 without a change.
    const net2 = hub()
      .trip('IC 7', [
        ['a', '1', '08:05'],
        ['b', '1', '08:38'],
      ])
      .build();
    const q2 = query(net2, 'a', 'b', '07:59', { windowS: 0 });
    const engine2 = engineFor(net2);
    const plan = engine2.plan(q2);
    // The journey leaving inside the window stays in pass 2 next to IC 7.
    expect(
      plan.pass2.some((j) => j.dep === net2.time('07:59') && j.arr === net2.time('08:40')),
    ).toBe(true);
    // Decision M12: leaving at 08:05 instead arrives 2 minutes earlier, so this bet saves
    // nothing (-120 s) and is not shown; the diagnosis names that official itinerary.
    expect(plan.result.aggressive).toEqual([]);
    const d = engine2.explainTransfer(q2, expected(net2, 'hub', 'IC 1', 'IC 2'));
    expect(d.kind).toBe('saves-no-time');
    if (d.kind === 'saves-no-time') {
      expect([trains(d.itinerary), d.itinerary.departure, d.itinerary.arrival]).toEqual([
        ['7'],
        net2.time('08:05'),
        net2.time('08:38'),
      ]);
      expect(d.itinerary.kind).toBe('baseline');
    }
  });

  it('hides a bet that saves no time against an official option (decision M12)', () => {
    // An official route via c (IC 1, IC 8, IC 9, changing twice) also reaches b at 08:40. It
    // has more transfers, so it does not dominate the 1-transfer bet, but the bet saves nothing.
    const same = hub()
      .station('d', 'D', ['1'])
      .trip('IC 8', [
        ['c', '1', '08:34'],
        ['d', '1', '08:36'],
      ])
      .trip('IC 9', [
        ['d', '1', '08:39:30'],
        ['b', '1', '08:40'],
      ])
      .build();
    const r = engineFor(same).search(query(same, 'a', 'b', '07:59'));
    expect(r.baseline.map((b) => [trains(b), b.arrival])).toContainEqual([
      ['1', '8', '9'],
      same.time('08:40'),
    ]);
    expect(r.aggressive).toEqual([]);
    const d = engineFor(same).explainTransfer(
      query(same, 'a', 'b', '07:59'),
      expected(same, 'hub', 'IC 1', 'IC 2'),
    );
    expect(d.kind).toBe('saves-no-time');
    if (d.kind === 'saves-no-time') {
      expect([trains(d.itinerary), d.itinerary.departure, d.itinerary.arrival]).toEqual([
        ['1', '8', '9'],
        same.time('07:59'),
        same.time('08:40'),
      ]);
    }
    // Without that route the same change saves 15 minutes and is shown.
    const net0 = hub().build();
    expect(engineFor(net0).search(query(net0, 'a', 'b', '07:59')).aggressive).toHaveLength(1);
  });

  it('keeps a bet without an official reference (time saved unknown, decision M12)', () => {
    // NS forbids IC 4 → IC 3, so no official journey leaves at 08:10 or later.
    const net = hub().rule('hub', '5', '14', 3, { fromTrip: 'IC 4', toTrip: 'IC 3' }).build();
    const r = engineFor(net).search(query(net, 'a', 'b', '07:59'));
    const unreferenced = r.aggressive.find((it) => trains(it)[0] === '4');
    expect(unreferenced).toBeDefined();
    expect(unreferenced?.savingS).toBeNull();
  });

  it('says when the destination cannot be reached after the onward train', () => {
    const dead = hub()
      .trip('IC 6', [
        ['hub', '14', '08:06'],
        ['c', '1', '08:30'],
      ])
      .build();
    const d = engineFor(dead).explainTransfer(
      query(dead, 'a', 'b', '07:59'),
      expected(dead, 'hub', 'IC 1', 'IC 6'),
    );
    expect(d).toMatchObject({
      kind: 'outside-window',
      detail: expect.stringContaining('destination'),
    });
  });

  it('reports stations, calls, and boarding rules that make it impossible', () => {
    expect(
      engine.explainTransfer(q, {
        ...expected(net, 'hub', 'IC 1', 'IC 2'),
        complexId: 'stoparea:zz',
      }),
    ).toMatchObject({
      kind: 'no-path',
      detail: expect.stringContaining('stoparea:zz'),
    });
    expect(engine.explainTransfer(q, expected(net, 'c', 'IC 1', 'IC 2'))).toMatchObject({
      kind: 'no-path',
      detail: expect.stringContaining('does not call'),
    });
    const e = net.snapshot.events;
    const ic1Hub = net.snapshot.trips[net.tripIdx('IC 1')]!.firstEvent + 1;
    const ic2Hub = net.snapshot.trips[net.tripIdx('IC 2')]!.firstEvent;
    const noAlight = {
      ...net.snapshot,
      events: { ...e, dropOff: e.dropOff.map((v, i) => (i === ic1Hub ? 1 : v)) },
    };
    expect(
      engineFor(net, { snapshot: noAlight }).explainTransfer(
        q,
        expected(net, 'hub', 'IC 1', 'IC 2'),
      ),
    ).toMatchObject({
      kind: 'no-path',
      detail: expect.stringContaining('does not let passengers off'),
    });
    const noBoard = {
      ...net.snapshot,
      events: { ...e, pickup: e.pickup.map((v, i) => (i === ic2Hub ? 1 : v)) },
    };
    const blocked = engineFor(net, { snapshot: noBoard });
    expect(blocked.search(q).aggressive).toEqual([]);
    expect(blocked.explainTransfer(q, expected(net, 'hub', 'IC 1', 'IC 2'))).toMatchObject({
      kind: 'no-path',
      detail: expect.stringContaining('does not take passengers'),
    });
  });

  it('reports no legal path when the models have none', () => {
    const none: TransferModels = {
      conservative: { kind: 'conservative', estimate: () => null },
      aggressive: { kind: 'aggressive', estimate: () => null },
    };
    const d = createEngine(net.snapshot, none, createRiskModel(net.snapshot)).explainTransfer(
      q,
      expected(net, 'hub', 'IC 1', 'IC 2'),
    );
    expect(d).toMatchObject({
      kind: 'no-path',
      detail: expect.stringContaining('no legal walking path'),
    });
  });
});

describe('overnight and across service dates', () => {
  it('plans through midnight with absolute times', () => {
    const net = network('20261211')
      .station('a', 'A', ['1'])
      .station('hub', 'Hub', ['5', '14'])
      .station('b', 'B', ['1'])
      .trip('IC 9', [
        ['a', '1', '23:50'],
        ['hub', '5', '24:10'],
      ])
      .trip(
        'IC 10',
        [
          ['hub', '14', '00:12'],
          ['b', '1', '00:40'],
        ],
        { serviceDate: '20261212' },
      )
      .trip(
        'IC 11',
        [
          ['hub', '14', '00:30'],
          ['b', '1', '01:00'],
        ],
        { serviceDate: '20261212' },
      )
      .build();
    const r = engineFor(net).search(query(net, 'a', 'b', '23:45'));
    expect(net.time('24:10')).toBe(net.time('00:10', '20261212'));
    const it = r.aggressive[0]!;
    expect(it.arrival).toBe(net.time('00:40', '20261212'));
    expect(trains(it)).toEqual(['9', '10']);
    expect(transfers(it)[0]!.fallback?.arrival).toBe(net.time('01:00', '20261212'));
    expect(r.baseline.map((b) => b.arrival)).toEqual([net.time('01:00', '20261212')]);
  });
});

describe('fallbackFrom', () => {
  const net = hub().build();
  const engine = engineFor(net);

  it('finds the best conservative continuation, skipping excluded trips', () => {
    const it = engine.fallbackFrom(
      { complexId: 'stoparea:hub', platformId: 'hub-5', time: net.time('08:03') },
      'stoparea:b',
      [net.snapshot.trips[net.tripIdx('IC 2')]!.id, 'unknown@1'],
    )!;
    expect(it).toMatchObject({ kind: 'baseline', arrival: net.time('08:55') });
    expect(trains(it)).toEqual(['3']);
    // Not excluded, IC 2 is still 2 minutes away: too little for the official 180 s.
    expect(
      engine.fallbackFrom(
        { complexId: 'stoparea:hub', platformId: 'hub-5', time: net.time('08:03') },
        'stoparea:b',
        [],
      )?.arrival,
    ).toBe(net.time('08:55'));
  });

  it('returns null when there is nothing to fall back on or the input is wrong', () => {
    const at = { complexId: 'stoparea:hub', platformId: 'hub-5', time: net.time('09:00') };
    expect(engine.fallbackFrom(at, 'stoparea:b', [])).toBeNull();
    expect(engine.fallbackFrom({ ...at, complexId: 'stoparea:zz' }, 'stoparea:b', [])).toBeNull();
    expect(engine.fallbackFrom({ ...at, platformId: 'zz' }, 'stoparea:b', [])).toBeNull();
    expect(engine.fallbackFrom({ ...at, platformId: 'a-1' }, 'stoparea:b', [])).toBeNull();
    expect(engine.fallbackFrom(at, 'stoparea:zz', [])).toBeNull();
  });
});
