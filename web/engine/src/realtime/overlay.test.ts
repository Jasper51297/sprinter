import { describe, expect, it } from 'vitest';
import type { DelayModel, RealtimeOverlay, StopUpdate, TripUpdate } from '@sprinter/contracts';
import type { Query, TransferLeg } from '../contracts.ts';
import { SprinterEngine } from '../engine.ts';
import { DEFAULT_PROFILES } from '../profiles.ts';
import { createRiskModel, normalCdf } from '../risk/index.ts';
import { network, type BuiltNetwork } from '../testing/dsl.ts';
import { createTransferModels } from '../transfer/index.ts';
import { applyOverlay } from './overlay.ts';

const stop = (seq: number, over: Partial<StopUpdate> = {}): StopUpdate => ({
  seq,
  arrival_delay_s: null,
  departure_delay_s: null,
  actual_platform_code: null,
  skipped: false,
  ...over,
});

function overlayOf(trips: TripUpdate[], asOf = 0): RealtimeOverlay {
  return { format_version: 1, as_of: asOf, snapshot_id: 'dsl', sources: [], trips };
}

/** a → hub (5) → c with IC 1; hub (14) → b with IC 2 (2 minutes later) and IC 3 (15 minutes). */
function hub() {
  return network()
    .station('a', 'A', ['1'])
    .station('hub', 'Hub', ['5', '5a', '14', null])
    .station('b', 'B', ['1'])
    .station('c', 'C', ['1'])
    .trip('IC 1', [
      ['a', '1', '07:59'],
      ['hub', '5', '08:03', '08:04'],
      ['c', '1', '08:30'],
    ])
    .trip('IC 2', [
      ['hub', '14', '08:05'],
      ['b', '1', '08:40'],
    ])
    .trip('IC 3', [
      ['hub', '14', '08:20'],
      ['b', '1', '08:55'],
    ]);
}

const tripId = (net: BuiltNetwork, label: string) => net.snapshot.trips[net.tripIdx(label)]!.id;

describe('applyOverlay', () => {
  const net = hub().build();
  const index = new Map(net.snapshot.trips.map((t, i) => [t.id, i]));
  const first = net.snapshot.trips[net.tripIdx('IC 1')]!.firstEvent;

  it('propagates delays to later stops and keeps times consistent', () => {
    const ev = applyOverlay(
      net.snapshot,
      overlayOf([
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [stop(2, { arrival_delay_s: 120 })],
        },
      ]),
      index,
    );
    expect(ev.arrival[first]).toBe(net.time('07:59'));
    expect(ev.arrival[first + 1]).toBe(net.time('08:05'));
    // No departure delay given: the arrival delay carries over to the departure and onwards.
    expect(ev.departure[first + 1]).toBe(net.time('08:06'));
    expect(ev.arrival[first + 2]).toBe(net.time('08:32'));
    expect(ev.tripRealtime[net.tripIdx('IC 1')]).toBe(1);
    expect(ev.tripRealtime[net.tripIdx('IC 2')]).toBe(0);
  });

  it('never lets a stop depart before it arrives or arrive before the previous departure', () => {
    const ev = applyOverlay(
      net.snapshot,
      overlayOf([
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [
            stop(1, { departure_delay_s: 1800 }),
            stop(2, { arrival_delay_s: 0, departure_delay_s: -300 }),
          ],
        },
      ]),
      index,
    );
    expect(ev.departure[first]).toBe(net.time('08:29'));
    expect(ev.arrival[first + 1]).toBe(net.time('08:29'));
    expect(ev.departure[first + 1]).toBe(net.time('08:29'));
    expect(ev.arrival[first + 2]).toBeGreaterThanOrEqual(ev.departure[first + 1]!);
  });

  it('handles cancellations, skipped stops, platform changes and unknown trips', () => {
    const ev = applyOverlay(
      net.snapshot,
      overlayOf([
        { trip_id: tripId(net, 'IC 3'), cancelled: true, stops: [] },
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [
            stop(2, { skipped: true, actual_platform_code: '5a' }),
            stop(3, { actual_platform_code: '99' }),
          ],
        },
        { trip_id: 'nope@20261211', cancelled: true, stops: [] },
      ]),
      index,
    );
    const ic3 = net.snapshot.trips[net.tripIdx('IC 3')]!.firstEvent;
    expect(ev.tripCancelled[net.tripIdx('IC 3')]).toBe(1);
    expect([ev.pickup[ic3], ev.dropOff[ic3 + 1]]).toEqual([1, 1]);
    expect([ev.pickup[first + 1], ev.dropOff[first + 1]]).toEqual([1, 1]);
    expect(ev.platformIdx[first + 1]).toBe(net.platformIdx('hub', '5a'));
    expect(ev.platformIdx[first + 2]).toBe(net.platformIdx('c', '1'));
    expect(ev.platformUnresolved[first + 2]).toBe(1);
  });
});

describe('engine with a realtime overlay', () => {
  const running = DEFAULT_PROFILES.running;
  const q = (net: BuiltNetwork, over: Partial<Query> = {}): Query => ({
    from: 'stoparea:a',
    to: 'stoparea:b',
    departAfter: net.time('07:59'),
    windowS: 3600,
    profile: running,
    maxTransfers: 3,
    ...over,
  });
  const expectedTransfer = (net: BuiltNetwork) => ({
    complexId: 'stoparea:hub',
    arriveTripId: tripId(net, 'IC 1'),
    departTripId: tripId(net, 'IC 2'),
  });
  const engineFor = (net: BuiltNetwork, delayModel?: DelayModel) =>
    new SprinterEngine(
      net.snapshot,
      createTransferModels(net.snapshot, net.stations),
      createRiskModel(net.snapshot, delayModel),
    );
  const leg = (it: { legs: readonly { kind: string }[] }) =>
    it.legs.find((l) => l.kind === 'transfer') as TransferLeg;

  it('drops a cancelled onward train and says why', () => {
    const net = hub().build();
    const engine = engineFor(net);
    const overlay = overlayOf([{ trip_id: tripId(net, 'IC 2'), cancelled: true, stops: [] }]);
    expect(engine.search(q(net)).aggressive).toHaveLength(1);
    expect(engine.search(q(net), overlay).aggressive).toEqual([]);
    expect(engine.explainTransfer(q(net), expectedTransfer(net), overlay)).toMatchObject({
      kind: 'no-path',
      detail: 'train 2 is cancelled (realtime)',
    });
  });

  it('uses realtime arrival times: a late inbound train makes the change infeasible', () => {
    const net = hub().build();
    const overlay = overlayOf([
      { trip_id: tripId(net, 'IC 1'), cancelled: false, stops: [stop(2, { arrival_delay_s: 60 })] },
    ]);
    const d = engineFor(net).explainTransfer(q(net), expectedTransfer(net), overlay);
    expect(d).toMatchObject({ kind: 'infeasible', availableS: 60 });
  });

  it('moves a train to its actual platform and confirms it', () => {
    const net = hub().build();
    const overlay = overlayOf([
      {
        trip_id: tripId(net, 'IC 2'),
        cancelled: false,
        stops: [stop(1, { actual_platform_code: '5a' })],
      },
    ]);
    const it = engineFor(net).search(q(net), overlay).aggressive;
    // On the same physical platform as 5 the change needs ~40 s: no longer tight for 120 s?
    // It still is: the official rule is 180 s.
    expect(it).toHaveLength(1);
    const l = leg(it[0]!);
    expect(l.needed.seconds).toBeCloseTo(8 + 20 / 3.2 + 10 / 3.2 + 20 + 3, 9);
    expect(l.to).toEqual({
      plannedIdx: net.platformIdx('hub', '14'),
      actualIdx: net.platformIdx('hub', '5a'),
      confirmed: true,
    });
    expect(l.from).toEqual({
      plannedIdx: net.platformIdx('hub', '5'),
      actualIdx: null,
      confirmed: false,
    });
    expect(it[0]!.worstSlackBand).toBe(1);
  });

  it('keeps the planned platform, unconfirmed, when the actual code is unknown', () => {
    const net = hub().build();
    const overlay = overlayOf([
      {
        trip_id: tripId(net, 'IC 2'),
        cancelled: false,
        stops: [stop(1, { actual_platform_code: '99' })],
      },
    ]);
    const l = leg(engineFor(net).search(q(net), overlay).aggressive[0]!);
    expect(l.to).toEqual({
      plannedIdx: net.platformIdx('hub', '14'),
      actualIdx: null,
      confirmed: false,
    });
  });

  it('assesses live risk from the realtime delay (point value, 30 s residual)', () => {
    const net = hub()
      .walk('hub', '5', '14', {
        horizontal_m: 150,
        stairs_down_rise_m: 6,
        stairs_up_rise_m: 6,
        geometry: 'osm',
      })
      .build();
    const model: DelayModel = {
      format_version: 1,
      built_at: 0,
      source: 'test',
      months: [],
      bin_edges_s: [0, 60],
      entries: [
        {
          level: 'global',
          series: null,
          station: null,
          bucket: null,
          n: 50,
          arrival_delay_counts: [50],
          p_platform_change: null,
        },
      ],
    };
    const overlay = overlayOf(
      [
        {
          trip_id: tripId(net, 'IC 1'),
          cancelled: false,
          stops: [stop(2, { arrival_delay_s: 10 })],
        },
      ],
      net.time('07:59') - 30,
    );
    const engine = engineFor(net, model);
    const first = engine.search(q(net), overlay);
    const l = leg(first.aggressive[0]!);
    expect(l.availableS).toBe(110);
    expect(l.risk.pMake).toBeCloseTo(normalCdf(l.slackS / Math.sqrt(10 ** 2 + 30 ** 2)), 9);
    expect(l.risk.drivers[0]).toMatchObject({ kind: 'inbound-delay' });
    // The same overlay object is reused (cached timetable): same answer.
    expect(engine.search(q(net), overlay)).toEqual(first);
  });
});
