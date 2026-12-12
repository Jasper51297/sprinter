/**
 * A search's cost must not depend on how many days the snapshot holds beyond the query's time
 * range (5-day snapshots instead of 2). The same network is replicated on several service dates:
 * results for one day must be identical whatever the other days, and the deterministic work
 * measures (runs, rounds, labels, boardings) must not grow with the extra days.
 */
import { describe, expect, it } from 'vitest';
import type { Query, SearchResult } from './contracts.ts';
import { JOURNEY_HORIZON_S, SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createRiskModel } from './risk/index.ts';
import { network, type BuiltNetwork } from './testing/dsl.ts';
import { createTransferModels } from './transfer/index.ts';

/** Monday 14 December 2026 and the four days after it. */
const DATES = ['20261214', '20261215', '20261216', '20261217', '20261218'] as const;

const pad = (n: number) => String(n).padStart(2, '0');
/** GTFS-style time on the service date, from minutes after midnight (may exceed 24:00). */
const at = (min: number) => `${pad(Math.floor(min / 60))}:${pad(min % 60)}`;

/**
 * a → b → c (SPR, every 30 min, the last one running past midnight), b → d (IC, two minutes
 * after each SPR arrives: only the personal model makes most of these changes), c → d (ST,
 * hourly), and a night IC from b after midnight. Each day has a designated connection and a
 * forbidden one at b. Trips of day d are labelled 'SPR x<d> <n>' (unique per day).
 */
function replicated(days: readonly number[]): BuiltNetwork {
  const n = network(DATES[0])
    .station('a', 'Alpha', ['1'])
    .station('b', 'Bravo', ['1', '2'])
    .station('c', 'Charlie', ['1', '2'])
    .station('d', 'Delta', ['1'])
    .walk('b', '1', '2', { horizontal_m: 60, geometry: 'osm' })
    .walk('c', '1', '2', { horizontal_m: 80, geometry: 'osm' });
  for (const d of days) {
    const date = DATES[d] as string;
    const lab = (product: string, k: number) => `${product} x${d} ${k}`;
    for (let k = 0; k < 36; k++) {
      const t = 6 * 60 + 30 * k;
      n.trip(
        lab('SPR', k),
        [
          ['a', '1', at(t)],
          ['b', '1', at(t + 12), at(t + 13)],
          ['c', '1', at(t + 30)],
        ],
        { serviceDate: date },
      );
      n.trip(
        lab('IC', k),
        [
          ['b', '2', at(t + 14)],
          ['d', '1', at(t + 39)],
        ],
        { serviceDate: date },
      );
    }
    for (let k = 0; k < 18; k++) {
      const t = 6 * 60 + 45 + 60 * k;
      n.trip(
        lab('ST', k),
        [
          ['c', '2', at(t)],
          ['d', '1', at(t + 20)],
        ],
        { serviceDate: date },
      );
    }
    // After midnight, still on this service date.
    n.trip(
      lab('SPR', 99),
      [
        ['a', '1', '23:55'],
        ['b', '1', '24:07', '24:08'],
        ['c', '1', '24:25'],
      ],
      { serviceDate: date },
    );
    n.trip(
      lab('IC', 99),
      [
        ['b', '2', '24:30'],
        ['d', '1', '24:55'],
      ],
      { serviceDate: date },
    );
    n.rule('b', '1', '2', 0, { fromTrip: lab('SPR', 4), toTrip: lab('IC', 4) });
    n.rule('b', '1', '2', 3, { fromTrip: lab('SPR', 5), toTrip: lab('IC', 6) });
  }
  return n.build();
}

function engineFor(net: BuiltNetwork) {
  return new SprinterEngine(
    net.snapshot,
    createTransferModels(net.snapshot, net.stations),
    createRiskModel(net.snapshot),
  );
}

function query(net: BuiltNetwork, from: string, to: string, time: string, day: number): Query {
  return {
    from: `stoparea:${from}`,
    to: `stoparea:${to}`,
    departAfter: net.time(time, DATES[day]),
    windowS: 3600,
    profile: DEFAULT_PROFILES.running,
    maxTransfers: 3,
  };
}

/** The result with trip indices replaced by trip ids (indices differ between snapshots). */
function canonical(net: BuiltNetwork, result: SearchResult): string {
  const tripKeys = new Set(['tripIdx', 'inboundTripIdx', 'onwardTripIdx']);
  return JSON.stringify({ baseline: result.baseline, aggressive: result.aggressive }, (k, v) =>
    tripKeys.has(k) && typeof v === 'number' ? net.snapshot.trips[v]?.id : (v as unknown),
  );
}

function run(days: readonly number[], from: string, to: string, time: string, day: number) {
  const net = replicated(days);
  const result = engineFor(net).search(query(net, from, to, time, day));
  return { net, result, text: canonical(net, result) };
}

describe('a snapshot with more days costs a search nothing extra', () => {
  it('gives the same Monday results and does the same work with 2, 3 or 5 days', () => {
    const one = run([0], 'a', 'd', '08:00', 0);
    const two = run([0, 1], 'a', 'd', '08:00', 0);
    const three = run([0, 1, 2], 'a', 'd', '08:00', 0);
    const five = run([0, 1, 2, 3, 4], 'a', 'd', '08:00', 0);
    // The query itself is not trivial: official and personal-only options both appear.
    expect(five.result.baseline.length).toBeGreaterThan(1);
    expect(five.result.aggressive.length).toBeGreaterThan(0);
    for (const other of [two, three, five]) {
      expect(other.text).toBe(one.text);
    }
    // Tuesday lies inside the 24 h horizon, so it can add work over a Monday-only snapshot;
    // the days after it add none.
    expect(five.result.diagnostics.boardings).toBeGreaterThan(0);
    expect(three.result.diagnostics).toEqual(two.result.diagnostics);
    expect(five.result.diagnostics).toEqual(two.result.diagnostics);
  });

  it('answers a query on the last day exactly like a snapshot of that day alone', () => {
    const alone = run([4], 'a', 'd', '08:00', 4);
    const last = run([0, 1, 2, 3, 4], 'a', 'd', '08:00', 4);
    expect(last.result.baseline.length).toBeGreaterThan(1);
    expect(last.text).toBe(alone.text);
    // The four earlier days cost no boardings and no labels.
    expect(last.result.diagnostics).toEqual(alone.result.diagnostics);
  });

  it('uses a train of the previous service date just after midnight', () => {
    // Tuesday 00:00 at b: Monday's last SPR (service date 14 December) leaves b at 00:08.
    const two = run([0, 1], 'b', 'c', '00:00', 1);
    const five = run([0, 1, 2, 3, 4], 'b', 'c', '00:00', 1);
    const first = two.result.baseline[0];
    const ride = first?.legs[0];
    expect(ride?.kind === 'ride' ? ride.tripId : null).toBe('SPR x0 99@20261214');
    expect(first?.departure).toBe(two.net.time('24:08', DATES[0]));
    expect(five.text).toBe(two.text);
    expect(five.result.diagnostics).toEqual(two.result.diagnostics);
  });
});

describe('the journey horizon', () => {
  /** p → q in the window on Monday, then q → r on a later day at `onward` (GTFS time). */
  const net = (onwardDate: string, onward: string) =>
    network(DATES[0])
      .station('p', 'Papa', ['1'])
      .station('q', 'Quebec', ['1'])
      .station('r', 'Romeo', ['1'])
      .trip('SPR 1', [
        ['p', '1', '11:30'],
        ['q', '1', '11:50'],
      ])
      .trip(
        'SPR 2',
        [
          ['q', '1', onward],
          ['r', '1', at(Number(onward.slice(0, 2)) * 60 + Number(onward.slice(3)) + 30)],
        ],
        { serviceDate: onwardDate },
      )
      .build();
  const plan = (n: BuiltNetwork) =>
    engineFor(n).search({
      from: 'stoparea:p',
      to: 'stoparea:r',
      departAfter: n.time('11:00'),
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 2,
    });

  it('is 24 hours after the end of the window', () => {
    expect(JOURNEY_HORIZON_S).toBe(24 * 3600);
  });

  it('boards a train up to 24 h after the window, not later', () => {
    // Window ends Monday 12:00. Tuesday 11:59 is inside the horizon, Tuesday 12:01 is not.
    const inside = plan(net(DATES[1], '11:59'));
    expect(inside.baseline.map((i) => i.transfers)).toEqual([1]);
    expect(plan(net(DATES[1], '12:01')).baseline).toEqual([]);
    // Two days later: not found either.
    expect(plan(net(DATES[2], '09:00')).baseline).toEqual([]);
  });

  it('stops at the horizon also for later trains with a designated connection', () => {
    // At q, IC 1 leaves just before the horizon (Tuesday 12:00) and IC 2 just after it; both
    // start earlier at o, before the horizon. IC 2 has a designated connection at s, so the
    // search would also try it after IC 1 (see raptor.ts).
    const tue = { serviceDate: DATES[1] };
    const n = network(DATES[0])
      .station('p', 'Papa', ['1'])
      .station('o', 'Oscar', ['1'])
      .station('q', 'Quebec', ['1'])
      .station('s', 'Sierra', ['1', '2'])
      .station('r', 'Romeo', ['1'])
      .trip('SPR 1', [
        ['p', '1', '11:30'],
        ['q', '1', '11:50'],
      ])
      .trip(
        'IC 1',
        [
          ['o', '1', '11:51'],
          ['q', '1', '11:56', '11:57'],
          ['s', '1', '12:10', '12:11'],
          ['r', '1', '12:30'],
        ],
        tue,
      )
      .trip(
        'IC 2',
        [
          ['o', '1', '11:55'],
          ['q', '1', '12:00', '12:01'],
          ['s', '1', '12:12', '12:13'],
          ['r', '1', '12:32'],
        ],
        tue,
      )
      .trip(
        'ST 1',
        [
          ['s', '2', '12:14'],
          ['r', '1', '12:40'],
        ],
        tue,
      )
      .rule('s', '1', '2', 0, { fromTrip: 'IC 2', toTrip: 'ST 1' })
      .build();
    const engine = engineFor(n);
    const q: Query = {
      from: 'stoparea:p',
      to: 'stoparea:r',
      departAfter: n.time('11:00'),
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 2,
    };
    const result = engine.search(q);
    const rides = result.baseline.map((i) =>
      i.legs.flatMap((l) => (l.kind === 'ride' ? [l.tripId.split('@')[0]] : [])),
    );
    expect(rides).toEqual([['SPR 1', 'IC 1']]);
    // The diagnosis searches use the same horizon: IC 2 cannot be reached.
    const d = engine.explainTransfer(q, {
      complexId: 'stoparea:s',
      arriveTripId: n.snapshot.trips[n.tripIdx('IC 2')]?.id ?? '',
      departTripId: n.snapshot.trips[n.tripIdx('ST 1')]?.id ?? '',
    });
    expect(d.kind).toBe('outside-window');
  });
});
