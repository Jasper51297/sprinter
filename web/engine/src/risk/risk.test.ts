import { describe, expect, it } from 'vitest';
import type { DelayEntry, DelayModel } from '@sprinter/contracts';
import type { CalibrationState, RiskInput, TransferEstimate } from '../contracts.ts';
import { network } from '../testing/dsl.ts';
import { DelayIndex, seriesOf } from './delay.ts';
import { bandOf, createRiskModel, erfc, normalCdf, REALTIME_STALE_S } from './index.ts';

const EDGES = [-300, -60, 0, 60, 120, 180, 240, 300, 420, 600, 900, 1800, 7200] as [
  number,
  number,
  ...number[],
];

function entry(
  level: DelayEntry['level'],
  counts: number[],
  keys: Partial<Pick<DelayEntry, 'series' | 'station' | 'bucket' | 'p_platform_change'>> = {},
): DelayEntry {
  const full = [...counts, ...Array<number>(12 - counts.length).fill(0)];
  return {
    level,
    series: keys.series ?? null,
    station: keys.station ?? null,
    bucket: keys.bucket ?? null,
    n: full.reduce((a, b) => a + b, 0),
    arrival_delay_counts: full,
    p_platform_change: keys.p_platform_change ?? null,
  };
}

function model(entries: DelayEntry[]): DelayModel {
  return {
    format_version: 1,
    built_at: 0,
    source: 'test',
    months: ['2026-09'],
    bin_edges_s: EDGES,
    entries,
  };
}

const estimate = (over: Partial<TransferEstimate> = {}): TransferEstimate => ({
  seconds: 100,
  sigmaS: 10,
  breakdown: {
    alight: 8,
    onPlatform: 6,
    horizontal: 40,
    vertical: 20,
    gates: 0,
    doorLead: 20,
    reserve: 3,
    calibration: 3,
  },
  path: {
    horizontal_m: 120,
    stairs_up_rise_m: 6,
    stairs_down_rise_m: 6,
    escalators: [],
    lifts: 0,
    safety_flags: [],
    geometry: 'osm',
    segments: [],
  },
  geometry: 'osm',
  assumptions: [],
  safetyFlags: [],
  ...over,
});

// 2026-12-14 (Monday) 08:03 Amsterdam: weekday-peak.
const PEAK = 1797231780;

const net = network('20261214')
  .station('sdm', 'Schiedam Centrum', ['1'], { iffCode: 'sdm' })
  .station('rtd', 'Rotterdam Centraal', ['6', '14', null], { iffCode: 'RTD' })
  .station('ut', 'Utrecht Centraal', ['5'])
  .trip('SPR 5015', [
    ['sdm', '1', '07:59'],
    ['rtd', '6', '08:03'],
  ])
  .trip('SPR 28527', [
    ['rtd', '14', '08:05'],
    ['ut', '5', '08:45'],
  ])
  .trip(
    'MET 7',
    [
      ['sdm', '1', '07:50'],
      ['rtd', null, '08:00'],
    ],
    { mode: 'metro' },
  )
  .trip('X', [
    ['rtd', '6', '08:10'],
    ['ut', '5', '08:50'],
  ])
  .rule('rtd', '6', '14', 3, { fromTrip: 'SPR 5015', toTrip: 'SPR 28527' })
  .rule('rtd', '6', '14', 1, { fromTrip: 'SPR 5015', toTrip: 'X' })
  .build();
const snap = net.snapshot;

const input = (over: Partial<RiskInput> = {}): RiskInput => ({
  slackS: 15,
  needed: estimate(),
  complexIdx: 1,
  inboundTripIdx: net.tripIdx('SPR 5015'),
  onwardTripIdx: net.tripIdx('SPR 28527'),
  at: PEAK,
  ...over,
});

describe('normal distribution', () => {
  it('matches known values', () => {
    expect(erfc(0)).toBeCloseTo(1, 7);
    expect(normalCdf(0)).toBeCloseTo(0.5, 7);
    expect(normalCdf(1.959964)).toBeCloseTo(0.975, 6);
    expect(normalCdf(-1.959964)).toBeCloseTo(0.025, 6);
    expect(normalCdf(8)).toBeCloseTo(1, 9);
    expect(normalCdf(-8)).toBeCloseTo(0, 9);
  });
});

describe('delay index', () => {
  it('derives the train series', () => {
    expect(seriesOf('3567')).toBe('3500');
    expect(seriesOf('28527')).toBe('28500');
    expect(seriesOf('99')).toBe('0');
    expect(seriesOf(null)).toBeNull();
    expect(seriesOf('IC12')).toBeNull();
  });

  it('takes the most specific entry with at least 30 samples', () => {
    const idx = new DelayIndex(
      model([
        entry('series_station_bucket', [0, 0, 40], {
          series: '5000',
          station: 'rtd',
          bucket: 'weekday-peak',
        }),
        entry('series_station_bucket', [0, 0, 10], {
          series: '28500',
          station: 'rtd',
          bucket: 'weekday-peak',
        }),
        entry('station_bucket', [0, 0, 0, 50], { station: 'rtd', bucket: 'weekday-peak' }),
        entry('station', [0, 0, 0, 0, 60], { station: 'ut' }),
        entry('global', [0, 0, 0, 0, 0, 70]),
      ]),
    );
    const at = (series: string | null, station: string | null) =>
      idx.select({ series, station, bucket: 'weekday-peak' })?.level;
    expect(at('5000', 'rtd')).toBe('series_station_bucket');
    expect(at('28500', 'rtd')).toBe('station_bucket'); // n = 10 is too few
    expect(at(null, 'rtd')).toBe('station_bucket');
    expect(at('5000', 'ut')).toBe('station');
    expect(at('5000', 'asd')).toBe('global');
    expect(at('5000', null)).toBe('global');
    expect(idx.select({ series: null, station: 'ut', bucket: 'weekend' })?.level).toBe('station');
  });

  it('has no entry without a usable global one', () => {
    expect(
      new DelayIndex(model([])).select({ series: null, station: null, bucket: 'weekend' }),
    ).toBeNull();
    expect(
      new DelayIndex(model([entry('global', [])])).select({
        series: null,
        station: null,
        bucket: 'weekend',
      }),
    ).toBeNull();
    // A small global entry is still used: it is the last resort.
    expect(
      new DelayIndex(model([entry('global', [5])])).select({
        series: null,
        station: null,
        bucket: 'weekend',
      })?.n,
    ).toBe(5);
  });

  it('finds the platform-change share at station+bucket, then station level', () => {
    const idx = new DelayIndex(
      model([
        entry('station_bucket', [40], {
          station: 'rtd',
          bucket: 'weekday-peak',
          p_platform_change: 0.2,
        }),
        entry('station_bucket', [40], { station: 'rtd', bucket: 'weekend' }),
        entry('station', [40], { station: 'rtd', p_platform_change: 0.05 }),
      ]),
    );
    expect(idx.platformChange({ series: null, station: 'rtd', bucket: 'weekday-peak' })).toBe(0.2);
    expect(idx.platformChange({ series: null, station: 'rtd', bucket: 'weekend' })).toBe(0.05);
    expect(idx.platformChange({ series: null, station: 'ut', bucket: 'weekend' })).toBeNull();
    expect(idx.platformChange({ series: null, station: null, bucket: 'weekend' })).toBeNull();
  });

  it('reads the histogram as whole minutes on the lower edges (the archive records minutes)', () => {
    // All samples in [0, 60): a point mass at 0, not spread over the minute.
    const zero = entry('global', [0, 0, 100]);
    const idx = new DelayIndex(model([zero]));
    const sigma = Math.sqrt(10 ** 2 + 300);
    for (const slack of [-30, 0, 30, 60, 90]) {
      expect(idx.pMake(zero, slack, sigma)).toBeCloseTo(normalCdf(slack / sigma), 12);
    }
    // A 120 s bin [300, 420) holds the whole minutes 300 and 360, half each.
    const wide = entry('global', [0, 0, 0, 0, 0, 0, 0, 10]);
    const p = new DelayIndex(model([wide])).pMake(wide, 400, sigma);
    expect(p).toBeCloseTo(
      0.5 * normalCdf((400 - 300) / sigma) + 0.5 * normalCdf((400 - 360) / sigma),
      12,
    );
    // A mixture of bins: the sum over every whole minute of its share.
    const mixed = entry('global', [3, 10, 40, 25, 10, 5, 3, 2, 1, 1, 0, 1]);
    const mixedIdx = new DelayIndex(model([mixed]));
    let expected = 0;
    mixed.arrival_delay_counts.forEach((count, b) => {
      const minutes: number[] = [];
      for (let v = EDGES[b]!; v < EDGES[b + 1]!; v += 60) minutes.push(v);
      for (const v of minutes)
        expected += (count / mixed.n / minutes.length) * normalCdf((45 - v) / sigma);
    });
    expect(mixedIdx.pMake(mixed, 45, sigma)).toBeCloseTo(expected, 12);
    // Same entry again: cached values give the same answer.
    expect(mixedIdx.pMake(mixed, 45, sigma)).toBeCloseTo(expected, 12);
    // Variance of a point mass is 0; of two equally likely minutes 60 s apart, 30².
    expect(idx.delayVariance(zero)).toBe(0);
    expect(new DelayIndex(model([wide])).delayVariance(wide)).toBeCloseTo(900, 9);
  });
});

describe('risk bands', () => {
  it('uses 0.9 and 0.7 as thresholds', () => {
    expect(bandOf(0.9)).toBe('high');
    expect(bandOf(0.8999)).toBe('medium');
    expect(bandOf(0.7)).toBe('medium');
    expect(bandOf(0.69)).toBe('low');
  });
});

describe('createRiskModel', () => {
  const onTime = model([
    entry('station_bucket', [5, 30, 60, 5], {
      station: 'rtd',
      bucket: 'weekday-peak',
      p_platform_change: 0.3,
    }),
    entry('global', [5, 20, 50, 15, 10]),
  ]);

  it('is unknown without a delay model (never a guess)', () => {
    const risk = createRiskModel(snap).assess(input());
    expect(risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(risk.drivers[0]?.kind).toBe('no-delay-history');
    expect(risk.drivers.map((d) => d.kind)).toContain('platform-not-confirmed');
  });

  it('is unknown for a metro inbound trip', () => {
    const risk = createRiskModel(snap, onTime).assess(
      input({ inboundTripIdx: net.tripIdx('MET 7') }),
    );
    expect(risk.pMake).toBeNull();
    expect(risk.drivers[0]).toMatchObject({
      kind: 'no-delay-history',
      detail: expect.stringContaining('metro'),
    });
  });

  it('is unknown with heuristic geometry, until outcomes are logged for the pair', () => {
    const heuristic = input({
      needed: estimate({ geometry: 'heuristic', sigmaS: 30 }),
      fromPlatformIdx: net.platformIdx('rtd', '6'),
      toPlatformIdx: net.platformIdx('rtd', '14'),
    });
    const risk = createRiskModel(snap, onTime).assess(heuristic);
    expect(risk).toMatchObject({ pMake: null, band: 'unknown' });
    expect(risk.drivers[0]?.kind).toBe('heuristic-geometry');
    const calibration: CalibrationState = {
      version: 1,
      personal: {} as CalibrationState['personal'],
      pairs: { 'stoparea:rtd|rtd-6|rtd-14|weekend': { betaS: 0, sigmaS: 10, n: 4 } },
    };
    expect(createRiskModel(snap, onTime, calibration).assess(heuristic).pMake).not.toBeNull();
    // Without the platform pair, there are no logged outcomes to rely on.
    expect(
      createRiskModel(snap, onTime, calibration).assess({
        slackS: heuristic.slackS,
        needed: heuristic.needed,
        complexIdx: heuristic.complexIdx,
        inboundTripIdx: heuristic.inboundTripIdx,
        onwardTripIdx: heuristic.onwardTripIdx,
        at: heuristic.at,
      }).pMake,
    ).toBeNull();
  });

  it('is unknown when the only path needs a lift (M4)', () => {
    const lift = estimate();
    const risk = createRiskModel(snap, onTime).assess(
      input({ needed: { ...lift, path: { ...lift.path, lifts: 1 } } }),
    );
    expect(risk.pMake).toBeNull();
    expect(risk.drivers[0]?.kind).toBe('lift-required');
  });

  it('is unknown when no histogram applies', () => {
    const risk = createRiskModel(snap, model([])).assess(input());
    expect(risk.pMake).toBeNull();
    expect(risk.drivers[0]).toMatchObject({
      kind: 'no-delay-history',
      detail: expect.stringContaining('usable'),
    });
  });

  it('estimates pMake from the histogram and lists the drivers', () => {
    const rm = createRiskModel(snap, onTime);
    const tight = rm.assess(input({ slackS: 15 }));
    const roomy = rm.assess(input({ slackS: 400 }));
    expect(tight.pMake).toBeGreaterThan(0);
    expect(tight.pMake!).toBeLessThan(roomy.pMake!);
    expect(roomy.band).toBe('high');
    expect(rm.assess(input({ slackS: -200 })).band).toBe('low');
    const kinds = tight.drivers.map((d) => d.kind);
    // Delay spread (bins up to 120 s) dominates σ² = 10² + 300 here.
    expect(kinds.slice(0, 2)).toEqual(['inbound-delay', 'model-uncertainty']);
    expect(kinds).toContain('platform-change-likely');
    expect(kinds).toContain('platform-not-confirmed');
    // A very uncertain transfer time dominates a narrow delay histogram.
    const narrow = createRiskModel(snap, model([entry('global', [0, 0, 100])]));
    expect(narrow.assess(input({ needed: estimate({ sigmaS: 60 }) })).drivers[0]?.kind).toBe(
      'model-uncertainty',
    );
  });

  it('uses the realtime delay in live mode and flags stale data', () => {
    const rm = createRiskModel(snap, onTime);
    const live = rm.assess(input({ slackS: 20, live: { inboundDelayS: 90, ageS: 30 } }));
    expect(live.pMake).toBeCloseTo(normalCdf(20 / Math.sqrt(100 + 900)), 9);
    expect(live.drivers[0]?.kind).toBe('inbound-delay');
    expect(live.drivers.map((d) => d.kind)).not.toContain('platform-not-confirmed');
    const onTimeLive = rm.assess(input({ live: { inboundDelayS: 0, ageS: REALTIME_STALE_S } }));
    expect(onTimeLive.drivers[0]?.kind).toBe('model-uncertainty');
    expect(onTimeLive.pMake).toBeCloseTo(normalCdf(15 / Math.sqrt(100 + 900)), 9);
    // Older than the freshness limit (M9: 60 s): history is used and the data is flagged.
    const stale = rm.assess(input({ live: { inboundDelayS: 0, ageS: REALTIME_STALE_S + 1 } }));
    expect(stale.pMake).toBeCloseTo(rm.assess(input()).pMake!, 12);
    expect(stale.drivers.map((d) => d.kind)).toContain('realtime-stale');
    // Live data that could not confirm the platform keeps "platform not confirmed".
    const unresolved = rm.assess(
      input({ live: { inboundDelayS: 0, ageS: 10 }, platformConfirmed: false }),
    );
    expect(unresolved.drivers.map((d) => d.kind)).toContain('platform-not-confirmed');
    expect(REALTIME_STALE_S).toBe(60);
  });

  it('names the official rule: not allowed, or the onward train may wait', () => {
    const rm = createRiskModel(snap, onTime);
    const pair = {
      fromPlatformIdx: net.platformIdx('rtd', '6'),
      toPlatformIdx: net.platformIdx('rtd', '14'),
    };
    expect(rm.assess(input(pair)).drivers.map((d) => d.kind)).toContain(
      'official-change-not-allowed',
    );
    expect(
      rm.assess(input({ ...pair, onwardTripIdx: net.tripIdx('X') })).drivers.map((d) => d.kind),
    ).toContain('onward-may-wait');
    // A plain pair without a rule adds neither.
    const plain = rm.assess(input({ ...pair, inboundTripIdx: net.tripIdx('MET 7') }));
    expect(plain.drivers.map((d) => d.kind)).not.toContain('onward-may-wait');
  });

  it('copes with a station without NS code and an unknown trip', () => {
    const noCode = { ...snap, complexes: snap.complexes.map((c) => ({ ...c, iffCode: null })) };
    expect(createRiskModel(noCode, onTime).assess(input()).pMake).not.toBeNull();
    expect(
      createRiskModel(snap, onTime).assess(input({ inboundTripIdx: -1 })).pMake,
    ).not.toBeNull();
  });
});
