/**
 * Property tests over random DSL networks (fast-check). Invariants of docs/engine.md:
 * - every emitted transfer satisfies needed ≤ available under the model that justified it;
 * - baseline transfers satisfy the official (conservative) rules; tight ones the personal model;
 * - itineraries are well formed: rides and transfers alternate, times move forward, boarding and
 *   alighting are allowed where they happen, and a transfer never "changes" to the same trip;
 * - pass 2 is never worse than pass 1: every pass-1 journey is matched or beaten by pass 2.
 */
import fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import type { ProfileId, Query, TransferContext } from './contracts.ts';
import { SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createRiskModel } from './risk/index.ts';
import { dominates } from './search/journey.ts';
import { network, type BuiltNetwork, type DslStop } from './testing/dsl.ts';
import { createTransferModels } from './transfer/index.ts';

const STATIONS = 5;
const CODES = ['1', '2', '3'] as const;

const arbStop = fc.record({
  station: fc.nat(STATIONS - 1),
  platform: fc.nat(3),
  travelS: fc.integer({ min: 60, max: 1500 }),
  dwellS: fc.integer({ min: 0, max: 180 }),
});

/**
 * A trip either starts freely, or is anchored to a stop of an earlier trip and leaves there
 * between 60 s before and 7 minutes after that trip arrives: this is what creates tight
 * connections (and impossible ones) for the engine to judge.
 */
const arbTrip = fc.record({
  startS: fc.integer({ min: 7 * 3600, max: 9 * 3600 }),
  metro: fc.boolean(),
  anchor: fc.option(
    fc.record({ trip: fc.nat(60), stop: fc.nat(4), offsetS: fc.integer({ min: -60, max: 420 }) }),
    { freq: 5 }, // nil (a free trip) with probability 1/5
  ),
  stops: fc.array(arbStop, { minLength: 1, maxLength: 4 }),
});

const arbRule = fc.record({
  station: fc.nat(STATIONS - 1),
  from: fc.nat(3),
  to: fc.nat(3),
  type: fc.constantFrom(0, 1, 2, 3) as fc.Arbitrary<0 | 1 | 2 | 3>,
  minS: fc.integer({ min: 0, max: 400 }),
  fromTrip: fc.option(fc.nat(40)),
  toTrip: fc.option(fc.nat(40)),
});

const arbWalk = fc.record({
  station: fc.nat(STATIONS - 1),
  from: fc.nat(3),
  to: fc.nat(3),
  horizontal: fc.integer({ min: 5, max: 400 }),
  up: fc.integer({ min: 0, max: 12 }),
  down: fc.integer({ min: 0, max: 12 }),
  escalator: fc.boolean(),
  lifts: fc.constantFrom(0, 0, 0, 1),
});

const arbCase = fc.record({
  platforms: fc.array(fc.integer({ min: 1, max: 3 }), { minLength: STATIONS, maxLength: STATIONS }),
  metro: fc.array(fc.boolean(), { minLength: STATIONS, maxLength: STATIONS }),
  trips: fc.array(arbTrip, { minLength: 8, maxLength: 30 }),
  rules: fc.array(arbRule, { maxLength: 10 }),
  walks: fc.array(arbWalk, { maxLength: 8 }),
  profile: fc.constantFrom<ProfileId>('relaxed', 'brisk', 'running', 'sprint'),
  /** The query starts where trip `fromTrip` starts and goes where trip `toTrip` ends. */
  fromTrip: fc.nat(60),
  toTrip: fc.nat(60),
  leadS: fc.integer({ min: 0, max: 900 }),
  windowS: fc.integer({ min: 600, max: 7200 }),
  maxTransfers: fc.constantFrom(0, 1, 2, 2, 3, 3),
});

type Case = typeof arbCase extends fc.Arbitrary<infer T> ? T : never;

const hhmmss = (s: number) =>
  [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
    .map((v) => String(v).padStart(2, '0'))
    .join(':');

interface Built {
  readonly net: BuiltNetwork;
  readonly query: Omit<Query, 'profile'>;
}

/** Build a DSL network and a query from a random case (codes '1'..'3', metro null). */
function build(c: Case): Built | null {
  const codes = (st: number): (string | null)[] => [
    ...CODES.slice(0, c.platforms[st] as number),
    ...(c.metro[st] === true ? [null] : []),
  ];
  const pick = (st: number, i: number, metro: boolean): string | null => {
    const list = codes(st).filter((code) => (code === null) === metro);
    const all = list.length === 0 ? codes(st) : list;
    return all[i % all.length] as string | null;
  };
  const b = network();
  for (let st = 0; st < STATIONS; st++) {
    b.station(`s${st}`, `S${st}`, codes(st));
  }
  const built: {
    label: string;
    stops: { station: number; arrival: number; departure: number }[];
    /** Trips this one is (indirectly) anchored on. */
    ancestors: ReadonlySet<number>;
  }[] = [];
  c.trips.forEach((trip, t) => {
    const stops: { station: number; platform: number; arrival: number; departure: number }[] = [];
    let time = trip.startS;
    let station = (trip.stops[0] as { station: number }).station;
    let rest = trip.stops;
    let ancestors: ReadonlySet<number> = new Set();
    const anchor = trip.anchor === null || built.length === 0 ? null : trip.anchor;
    if (anchor !== null) {
      const atIdx = anchor.trip % built.length;
      const at = built[atIdx] as (typeof built)[number];
      ancestors = new Set([...at.ancestors, atIdx]);
      const calls = at.stops.slice(1);
      const call = calls[anchor.stop % calls.length] as (typeof calls)[number];
      station = call.station;
      time = Math.max(0, call.arrival + anchor.offsetS);
    } else {
      rest = trip.stops.slice(1);
    }
    stops.push({
      station,
      platform: (trip.stops[0] as { platform: number }).platform,
      arrival: time,
      departure: time,
    });
    time += (trip.stops[0] as { travelS: number }).travelS;
    for (const s of rest) {
      if (s.station === (stops[stops.length - 1] as { station: number }).station) {
        continue;
      }
      stops.push({
        station: s.station,
        platform: s.platform,
        arrival: time,
        departure: time + s.dwellS,
      });
      time += s.dwellS + s.travelS;
    }
    if (stops.length < 2) {
      return;
    }
    const label = `${trip.metro ? 'M' : 'IC'} ${t + 1}`;
    const dsl: DslStop[] = stops.map((s) => [
      `s${s.station}`,
      pick(s.station, s.platform, trip.metro),
      hhmmss(s.arrival),
      hhmmss(s.departure),
    ]);
    b.trip(label, dsl, { mode: trip.metro ? 'metro' : 'rail' });
    built.push({ label, stops, ancestors });
  });
  if (built.length < 2) {
    return null;
  }
  for (const r of c.rules) {
    const options: { minS?: number; fromTrip?: string; toTrip?: string } = {};
    if (r.type === 2) options.minS = r.minS;
    if (r.fromTrip !== null)
      options.fromTrip = (built[r.fromTrip % built.length] as { label: string }).label;
    if (r.toTrip !== null)
      options.toTrip = (built[r.toTrip % built.length] as { label: string }).label;
    b.rule(
      `s${r.station}`,
      pick(r.station, r.from, false),
      pick(r.station, r.to, false),
      r.type,
      options,
    );
  }
  for (const w of c.walks) {
    b.walk(`s${w.station}`, pick(w.station, w.from, false), pick(w.station, w.to, false), {
      horizontal_m: w.horizontal,
      stairs_up_rise_m: w.up,
      stairs_down_rise_m: w.down,
      escalators: w.escalator ? [{ direction: 'up', length_m: 20, rise_m: 6 }] : [],
      lifts: w.lifts,
      geometry: 'osm',
    });
  }
  // Mostly ask for a destination that a chain of anchored trips from the origin reaches.
  const originIdx = c.fromTrip % built.length;
  const origin = built[originIdx] as (typeof built)[number];
  const chained = built.filter((x) => x.ancestors.has(originIdx));
  const pool = chained.length > 0 && c.toTrip % 4 !== 0 ? chained : built;
  const destination = pool[c.toTrip % pool.length] as (typeof built)[number];
  const from = (origin.stops[0] as { station: number }).station;
  const to = (destination.stops.at(-1) as { station: number }).station;
  if (from === to) {
    return null;
  }
  const net = b.build();
  return {
    net,
    query: {
      from: `stoparea:s${from}`,
      to: `stoparea:s${to}`,
      departAfter: net.time(
        hhmmss(Math.max(0, (origin.stops[0] as { departure: number }).departure - c.leadS)),
      ),
      windowS: c.windowS,
      maxTransfers: c.maxTransfers,
    },
  };
}

describe('engine properties (random networks)', () => {
  it('only emits transfers that fit, in well-formed itineraries; pass 2 never worse than pass 1', () => {
    fc.assert(
      fc.property(arbCase, (c) => {
        const built = build(c);
        fc.pre(built !== null);
        if (built === null) return;
        const { net } = built;
        const snap = net.snapshot;
        const models = createTransferModels(snap, net.stations);
        const engine = new SprinterEngine(snap, models, createRiskModel(snap));
        const query: Query = { ...built.query, profile: DEFAULT_PROFILES[c.profile] };
        const plan = engine.plan(query);
        const { baseline, aggressive } = plan.result;

        for (const it of [...baseline, ...aggressive]) {
          expect(it.legs[0]?.kind).toBe('ride');
          expect(it.legs.at(-1)?.kind).toBe('ride');
          expect(it.transfers).toBeLessThanOrEqual(c.maxTransfers);
          expect(it.departure).toBeGreaterThanOrEqual(query.departAfter);
          expect(it.departure).toBeLessThanOrEqual(query.departAfter + query.windowS);
          let tight = 0;
          it.legs.forEach((leg, i) => {
            if (leg.kind === 'ride') {
              const trip = snap.trips[leg.tripIdx]!;
              const events = Array.from({ length: trip.eventCount }, (_, k) => trip.firstEvent + k);
              const board = events.find(
                (e) =>
                  snap.events.departure[e] === leg.departure &&
                  snap.events.platformIdx[e] === leg.from.plannedIdx,
              );
              const alight = events.find(
                (e) =>
                  snap.events.arrival[e] === leg.arrival &&
                  snap.events.platformIdx[e] === leg.to.plannedIdx,
              );
              expect(board).toBeDefined();
              expect(alight).toBeDefined();
              expect(snap.events.pickup[board!]).toBe(0);
              expect(snap.events.dropOff[alight!]).toBe(0);
              expect(alight!).toBeGreaterThan(board!);
              expect(i % 2).toBe(0);
              return;
            }
            expect(i % 2).toBe(1);
            const before = it.legs[i - 1]!;
            const after = it.legs[i + 1]!;
            if (before.kind !== 'ride' || after.kind !== 'ride')
              throw new Error('legs must alternate');
            expect(leg.inboundTripIdx).toBe(before.tripIdx);
            expect(leg.onwardTripIdx).toBe(after.tripIdx);
            expect(leg.inboundTripIdx).not.toBe(leg.onwardTripIdx);
            expect(leg.availableS).toBe(after.departure - before.arrival);
            expect(snap.platforms[leg.from.plannedIdx]!.complexIdx).toBe(leg.complexIdx);
            expect(snap.platforms[leg.to.plannedIdx]!.complexIdx).toBe(leg.complexIdx);
            // The invariant: needed ≤ available under the model that justified the transfer.
            expect(leg.needed.seconds).toBeLessThanOrEqual(leg.availableS + 1e-9);
            expect(leg.slackS).toBeGreaterThanOrEqual(-1e-9);
            const ctx: TransferContext = {
              complexIdx: leg.complexIdx,
              fromPlatformIdx: leg.from.plannedIdx,
              toPlatformIdx: leg.to.plannedIdx,
              profile: query.profile,
              at: before.arrival,
              inboundTripIdx: leg.inboundTripIdx,
              onwardTripIdx: leg.onwardTripIdx,
            };
            const official = models.conservative.estimate(ctx);
            const personal = models.aggressive.estimate(ctx);
            expect(leg.conservativeNeededS).toBe(official?.seconds ?? null);
            if (it.kind === 'baseline') {
              expect(official).not.toBeNull();
              expect(official!.seconds).toBeLessThanOrEqual(leg.availableS);
              expect(leg.tight).toBe(false);
            }
            if (leg.tight) {
              tight++;
              expect(personal!.seconds).toBeLessThanOrEqual(leg.availableS + 1e-9);
              expect(official === null || official.seconds > leg.availableS).toBe(true);
              expect(leg.fallback).not.toBeNull();
            }
            expect(leg.risk.drivers.length).toBeGreaterThan(0);
            expect(after.departure).toBeGreaterThanOrEqual(before.arrival);
          });
          if (it.kind === 'aggressive') {
            expect(tight).toBeGreaterThan(0);
            expect(it.label).toBe('sprinter-estimate');
          }
        }

        // Pass 2 is never worse than pass 1: the earliest arrival overall, and every pass-1
        // journey that leaves inside the window (each such departure has its own run) is
        // matched or beaten. Journeys found leaving after the window come from boarding a later
        // train within an in-window run, where departure is not a criterion (rRAPTOR).
        const windowEnd = query.departAfter + query.windowS;
        for (const j1 of plan.pass1.filter((j) => j.dep <= windowEnd)) {
          expect(plan.pass2.some((j2) => dominates(j2, j1, false))).toBe(true);
        }
        if (plan.pass1.length > 0) {
          expect(Math.min(...plan.pass2.map((j) => j.arr))).toBeLessThanOrEqual(
            Math.min(...plan.pass1.map((j) => j.arr)),
          );
        }
      }),
      { numRuns: 1000 },
    );
  }, 120_000);

  it('the fast path equals the full estimate for random platform pairs', () => {
    fc.assert(
      fc.property(arbCase, fc.nat(50), fc.nat(50), fc.nat(30), fc.nat(30), (c, a, b, t1, t2) => {
        const built = build(c);
        fc.pre(built !== null);
        if (built === null) return;
        const { net } = built;
        const snap = net.snapshot;
        const models = createTransferModels(snap, net.stations);
        const from = a % snap.platforms.length;
        const to = b % snap.platforms.length;
        const ctx: TransferContext = {
          complexIdx: snap.platforms[from]!.complexIdx,
          fromPlatformIdx: from,
          toPlatformIdx: to,
          profile: DEFAULT_PROFILES[c.profile],
          at: net.time('08:00'),
          inboundTripIdx: t1 % snap.trips.length,
          onwardTripIdx: t2 % snap.trips.length,
        };
        for (const model of [models.aggressive, models.conservative]) {
          const e = model.estimate(ctx);
          expect(model.neededSeconds(ctx)).toBe(e?.seconds ?? null);
          if (e !== null) {
            const sum = Object.values(e.breakdown).reduce((x, y) => x + y, 0);
            expect(e.seconds).toBeCloseTo(sum, 9);
            expect(e.sigmaS).toBeGreaterThan(0);
          }
        }
      }),
      { numRuns: 300 },
    );
  }, 60_000);
});
