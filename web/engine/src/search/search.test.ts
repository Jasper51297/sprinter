import { describe, expect, it } from 'vitest';
import { SprinterEngine } from '../engine.ts';
import { DEFAULT_PROFILES } from '../profiles.ts';
import { createRiskModel } from '../risk/index.ts';
import { network } from '../testing/dsl.ts';
import { createTransferModels } from '../transfer/index.ts';
import { dominates, pareto, type Journey } from './journey.ts';
import { McRaptor, slackBand } from './raptor.ts';
import { buildTimetable } from './timetable.ts';

const j = (dep: number, arr: number, transfers: number, band = 0): Journey => ({
  rides: [],
  dep,
  arr,
  transfers,
  band,
});

describe('slack bands', () => {
  it('uses 120 / 60 / 30 s thresholds', () => {
    expect([200, 120, 119, 60, 59, 30, 29, 0].map(slackBand)).toEqual([0, 0, 1, 1, 2, 2, 3, 3]);
  });
});

describe('Pareto filtering of journeys', () => {
  it('keeps later departures, earlier arrivals, fewer transfers and better bands', () => {
    expect(dominates(j(10, 50, 1), j(5, 50, 1), false)).toBe(true);
    expect(dominates(j(10, 50, 1, 3), j(10, 50, 1, 0), true)).toBe(false);
    expect(dominates(j(10, 50, 1, 3), j(10, 50, 1, 0), false)).toBe(true);
    const kept = pareto(
      [j(5, 50, 1), j(10, 50, 1), j(10, 45, 2), j(10, 50, 1), j(10, 60, 0)],
      false,
    );
    expect(kept).toEqual([j(10, 45, 2), j(10, 50, 1), j(10, 60, 0)]);
  });
});

describe('timetable patterns', () => {
  it('splits trips that overtake each other into separate patterns, and drops cancelled ones', () => {
    const net = network()
      .station('a', 'A', ['1'])
      .station('b', 'B', ['1'])
      .trip('SPR 1', [
        ['a', '1', '08:00'],
        ['b', '1', '08:40'],
      ])
      .trip('IC 2', [
        ['a', '1', '08:05'],
        ['b', '1', '08:30'],
      ])
      .trip('SPR 3', [
        ['a', '1', '08:30'],
        ['b', '1', '09:10'],
      ])
      .build();
    const index = new Map(net.snapshot.trips.map((t, i) => [t.id, i]));
    const tt = buildTimetable(net.snapshot, index);
    expect(tt.patternCount).toBe(2);
    const patterns = Array.from({ length: tt.patternCount }, (_, p) =>
      Array.from(tt.patTrips.subarray(tt.patTripStart[p], tt.patTripStart[p + 1])),
    );
    expect(patterns).toEqual([[0, 2], [1]]);
    const cancelled = buildTimetable(net.snapshot, index, {
      format_version: 1,
      as_of: 0,
      snapshot_id: 'dsl',
      sources: [],
      trips: [{ trip_id: net.snapshot.trips[1]!.id, cancelled: true, stops: [] }],
    });
    expect(cancelled.patternCount).toBe(1);
    expect(cancelled.overlay).not.toBeNull();
  });

  it('keeps trips with different boarding or alighting types in different patterns', () => {
    // Same platforms; at b, SPR 1 has pickup type 2 and SPR 2 drop-off type 1.
    const net = network()
      .station('a', 'A', ['1'])
      .station('b', 'B', ['1'])
      .station('c', 'C', ['1'])
      .trip('SPR 1', [
        ['a', '1', '08:00'],
        ['b', '1', '08:10'],
        ['c', '1', '08:20'],
      ])
      .trip('SPR 2', [
        ['a', '1', '08:30'],
        ['b', '1', '08:40'],
        ['c', '1', '08:50'],
      ])
      .build();
    const e = net.snapshot.events;
    const b1 = net.snapshot.trips[0]!.firstEvent + 1;
    const b2 = net.snapshot.trips[1]!.firstEvent + 1;
    const snapshot = {
      ...net.snapshot,
      events: {
        ...e,
        pickup: e.pickup.map((v, i) => (i === b1 ? 2 : v)),
        dropOff: e.dropOff.map((v, i) => (i === b2 ? 1 : v)),
      },
    };
    const tt = buildTimetable(snapshot, new Map(snapshot.trips.map((t, i) => [t.id, i])));
    expect(tt.patternCount).toBe(2);
  });

  it('handles a complex without platforms', () => {
    const net = network()
      .station('a', 'A', ['1'])
      .station('empty', 'Empty', [])
      .station('b', 'B', ['1'])
      .trip('X 1', [
        ['a', '1', '08:00'],
        ['b', '1', '08:10'],
      ])
      .build();
    const engine = new SprinterEngine(
      net.snapshot,
      createTransferModels(net.snapshot),
      createRiskModel(net.snapshot),
    );
    const r = engine.search({
      from: 'stoparea:empty',
      to: 'stoparea:b',
      departAfter: net.time('07:00'),
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 2,
    });
    expect([...r.baseline, ...r.aggressive]).toEqual([]);
  });
});

describe('McRAPTOR criteria', () => {
  const net = network()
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
    .trip('IC 3', [
      ['hub', '14', '08:20'],
      ['b', '1', '08:55'],
    ])
    .build();

  it('keeps a later, more comfortable connection when the band is a criterion', () => {
    const engine = new SprinterEngine(
      net.snapshot,
      createTransferModels(net.snapshot),
      createRiskModel(net.snapshot),
    );
    const plan = engine.plan({
      from: 'stoparea:a',
      to: 'stoparea:b',
      departAfter: net.time('07:59'),
      windowS: 0,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 1,
    });
    expect(plan.pass2.map((x) => [x.arr, x.band])).toEqual([
      [net.time('08:40'), 2],
      [net.time('08:55'), 0],
    ]);
    // Pass 1 has no band criterion: one journey.
    expect(plan.pass1.map((x) => x.arr)).toEqual([net.time('08:55')]);
  });

  it('stops after the ride limit and honours excluded and first-round trips', () => {
    const tt = buildTimetable(net.snapshot, new Map(net.snapshot.trips.map((t, i) => [t.id, i])));
    const search = (over: Partial<ConstructorParameters<typeof McRaptor>[0]>) =>
      new McRaptor({
        tt,
        needed: () => 60,
        useBand: true,
        maxTrips: 2,
        targetComplex: 2,
        skipComplexes: [1],
        ...over,
      }).runFrom([
        {
          platform: net.platformIdx('hub', '5'),
          time: net.time('08:03'),
          inboundTrip: 0,
          viaTransfer: true,
        },
      ]);
    // 60 s needed: IC 2 leaves 60 s slack (band 1), IC 3 is comfortable (band 0); both kept.
    expect(search({}).map((l) => l.trip)).toEqual([1, 2]);
    expect(search({ useBand: false }).map((l) => l.trip)).toEqual([1]);
    expect(search({ useBand: false, excludeTrips: new Set([1]) }).map((l) => l.trip)).toEqual([2]);
    expect(search({ firstRoundTrips: new Set([2]) }).map((l) => l.trip)).toEqual([2]);
    expect(search({ needed: () => null })).toEqual([]);
    expect(search({ maxTrips: 0 })).toEqual([]);
  });
});
