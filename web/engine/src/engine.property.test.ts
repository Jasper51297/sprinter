/**
 * Property tests over random DSL networks (fast-check), with trip-specific official rules,
 * realtime overlays (delays, skipped stops, cancellations, platform changes), calibration,
 * trips past midnight and on the next service date, and the whistle option (M11):
 * - pass 1 finds exactly the official-rule Pareto optima (departure, arrival, rides) that an
 *   exhaustive reference search finds (`referenceFront`, below: plain recursion over stop
 *   events, no RAPTOR);
 * - pass 2 is never worse than pass 1 (earliest arrival, and every in-window pass-1 journey);
 * - every emitted transfer satisfies needed ≤ available under the model that justified it, and
 *   a personal estimate never needs less than alight + gates + door lead (when respected) +
 *   reserve, whatever the calibration;
 * - itineraries are well formed: rides and transfers alternate, times move forward, boarding and
 *   alighting are allowed where they happen, and a transfer never "changes" to the same trip.
 */
import fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import type { RealtimeOverlay } from '@sprinter/contracts';
import type {
  CalibrationState,
  Mode,
  ProfileId,
  Query,
  TimetableSnapshot,
  TransferContext,
} from './contracts.ts';
import { SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { applyOverlay, plannedEvents, type EffectiveEvents } from './realtime/overlay.ts';
import { createRiskModel } from './risk/index.ts';
import { dominates } from './search/journey.ts';
import { network, type BuiltNetwork, type DslStop } from './testing/dsl.ts';
import { BEST_DOOR_ASSUMPTION, createTransferModels, doorLeadS } from './transfer/index.ts';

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
  startS: fc.oneof(
    { arbitrary: fc.integer({ min: 7 * 3600, max: 9 * 3600 }), weight: 4 },
    { arbitrary: fc.integer({ min: 23 * 3600 + 1800, max: 24 * 3600 + 1800 }), weight: 1 },
  ),
  /** When it starts after midnight: run it as a trip of the next service date. */
  nextDate: fc.boolean(),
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

const arbStopUpdate = fc.record({
  pos: fc.nat(4),
  arrival: fc.option(fc.integer({ min: -120, max: 600 })),
  departure: fc.option(fc.integer({ min: -120, max: 600 })),
  skipped: fc.integer({ min: 0, max: 9 }).map((v) => v < 2),
  platform: fc.option(fc.nat(3)),
});

const arbTripUpdate = fc.record({
  trip: fc.nat(60),
  cancelled: fc.integer({ min: 0, max: 9 }).map((v) => v === 0),
  stops: fc.array(arbStopUpdate, { maxLength: 3 }),
});

const arbCalibration = fc.option(
  fc.record({
    alpha: fc.integer({ min: 50, max: 150 }),
    pairs: fc.array(
      fc.record({
        station: fc.nat(STATIONS - 1),
        from: fc.nat(3),
        to: fc.nat(3),
        betaS: fc.integer({ min: -300, max: 60 }),
        bucket: fc.constantFrom('weekday-peak', 'weekday-offpeak', 'weekend'),
      }),
      { maxLength: 6 },
    ),
  }),
);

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
  /** Realtime: with probability 1/2 none at all. */
  overlay: fc.option(fc.array(arbTripUpdate, { maxLength: 8 })),
  calibration: arbCalibration,
  /** Decision M11: respect the NS door-close lead in personal plans. */
  respectDoorCloseLead: fc.boolean(),
});

type Case = typeof arbCase extends fc.Arbitrary<infer T> ? T : never;

const hhmmss = (s: number) =>
  [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
    .map((v) => String(v).padStart(2, '0'))
    .join(':');

interface Built {
  readonly net: BuiltNetwork;
  readonly query: Omit<Query, 'profile'>;
  readonly overlay: RealtimeOverlay | undefined;
  readonly calibration: CalibrationState | undefined;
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
    // After midnight, optionally a trip of the next service date (same absolute times).
    const nextDate = trip.nextDate && (stops[0] as { arrival: number }).arrival >= 86400;
    const shift = nextDate ? 86400 : 0;
    const dsl: DslStop[] = stops.map((s) => [
      `s${s.station}`,
      pick(s.station, s.platform, trip.metro),
      hhmmss(s.arrival - shift),
      hhmmss(s.departure - shift),
    ]);
    b.trip(label, dsl, {
      mode: trip.metro ? 'metro' : 'rail',
      ...(nextDate ? { serviceDate: '20261212' } : {}),
    });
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
  const overlay: RealtimeOverlay | undefined =
    c.overlay === null
      ? undefined
      : {
          format_version: 1,
          as_of: 0,
          snapshot_id: 'dsl',
          sources: [],
          trips: c.overlay.map((u) => {
            const target = built[u.trip % built.length] as (typeof built)[number];
            const trip = net.snapshot.trips[net.tripIdx(target.label)] as { id: string };
            return {
              trip_id: trip.id,
              cancelled: u.cancelled,
              stops: u.stops.map((st) => {
                const at = target.stops[st.pos % target.stops.length] as { station: number };
                return {
                  seq: (st.pos % target.stops.length) + 1,
                  arrival_delay_s: st.arrival,
                  departure_delay_s: st.departure,
                  skipped: st.skipped,
                  actual_platform_code:
                    st.platform === null ? null : pick(at.station, st.platform, false),
                };
              }),
            };
          }),
        };
  const calibration: CalibrationState | undefined =
    c.calibration === null
      ? undefined
      : {
          version: 1,
          personal: {
            relaxed: { alpha: c.calibration.alpha / 100, n: 5 },
            brisk: { alpha: c.calibration.alpha / 100, n: 5 },
            running: { alpha: c.calibration.alpha / 100, n: 5 },
            sprint: { alpha: c.calibration.alpha / 100, n: 5 },
          },
          pairs: Object.fromEntries(
            c.calibration.pairs.map((p) => [
              `stoparea:s${p.station}|s${p.station}-${pick(p.station, p.from, false) ?? 'm'}|s${p.station}-${pick(p.station, p.to, false) ?? 'm'}|${p.bucket}`,
              { betaS: p.betaS, sigmaS: 5, n: 3 },
            ]),
          ),
        };
  return {
    net,
    overlay,
    calibration,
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

type Front = readonly (readonly [dep: number, arr: number, rides: number])[];

/**
 * The reference: every official-rule journey, by plain recursion over stop events. A journey
 * boards at the origin inside the window, rides, and changes only where the conservative model
 * allows (needed ≤ departure − arrival, boarding and alighting permitted, never to the same
 * trip); it never gets off at the origin again, and ends when it gets off at the destination.
 * Returns the Pareto front over (leave later, arrive earlier, fewer rides).
 */
function referenceFront(
  snap: TimetableSnapshot,
  ev: EffectiveEvents,
  needed: (from: number, to: number, inTrip: number, outTrip: number, at: number) => number | null,
  origin: number,
  destination: number,
  windowStart: number,
  windowEnd: number,
  maxRides: number,
): Front {
  const tripOf = snap.events.tripIdx;
  const complexOf = (e: number) =>
    (snap.platforms[ev.platformIdx[e]!] as { complexIdx: number }).complexIdx;
  const lastOf = (e: number) => {
    const t = snap.trips[tripOf[e]!]!;
    return t.firstEvent + t.eventCount - 1;
  };
  const boardable: number[][] = snap.complexes.map(() => []);
  for (let e = 0; e < snap.events.length; e++) {
    if (ev.pickup[e] === 0 && e < lastOf(e)) boardable[complexOf(e)]!.push(e);
  }
  const memo = new Map<number, number>();
  /** Earliest arrival riding from boarding event b, with `rides` rides including this one. */
  const ride = (b: number, rides: number): number => {
    let best = Infinity;
    for (let a = b + 1; a <= lastOf(b); a++) {
      if (ev.dropOff[a] !== 0) continue;
      const c = complexOf(a);
      if (c === destination) best = Math.min(best, ev.arrival[a]!);
      else if (c !== origin && rides > 1) best = Math.min(best, change(a, rides - 1));
    }
    return best;
  };
  /** Earliest arrival after getting off at event a, with at most `rides` more rides. */
  const change = (a: number, rides: number): number => {
    const key = a * (maxRides + 1) + rides;
    const cached = memo.get(key);
    if (cached !== undefined) return cached;
    let best = Infinity;
    for (const b of boardable[complexOf(a)]!) {
      if (tripOf[b] === tripOf[a]) continue;
      const n = needed(
        ev.platformIdx[a]!,
        ev.platformIdx[b]!,
        tripOf[a]!,
        tripOf[b]!,
        ev.arrival[a]!,
      );
      if (n === null || !(ev.departure[b]! - ev.arrival[a]! >= n)) continue;
      best = Math.min(best, ride(b, rides));
    }
    memo.set(key, best);
    return best;
  };
  const points: [number, number, number][] = [];
  for (const b of boardable[origin]!) {
    const dep = ev.departure[b]!;
    if (dep < windowStart || dep > windowEnd) continue;
    for (let r = 1; r <= maxRides; r++) {
      const arr = ride(b, r);
      if (arr < Infinity) points.push([dep, arr, r]);
    }
  }
  return paretoFront(points);
}

function paretoFront(points: Front): Front {
  const unique = [...new Map(points.map((p) => [p.join(','), p])).values()];
  return unique
    .filter((p) => !unique.some((q) => q !== p && q[0] >= p[0] && q[1] <= p[1] && q[2] <= p[2]))
    .sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
}

describe('engine properties (random networks)', () => {
  it('pass 1 = exhaustive reference; pass 2 never worse; every transfer fits', () => {
    fc.assert(
      fc.property(arbCase, (c) => {
        const built = build(c);
        fc.pre(built !== null);
        if (built === null) return;
        const { net, overlay, calibration } = built;
        const snap = net.snapshot;
        const models = createTransferModels(snap, net.stations, calibration);
        const engine = new SprinterEngine(
          snap,
          models,
          createRiskModel(snap, undefined, calibration),
          calibration,
        );
        const profile = {
          ...DEFAULT_PROFILES[c.profile],
          respectDoorCloseLead: c.respectDoorCloseLead,
        };
        const query: Query = { ...built.query, profile };
        const plan = engine.plan(query, overlay);
        const { baseline, aggressive } = plan.result;
        const tripIndex = new Map(snap.trips.map((t, i) => [t.id, i]));
        const ev =
          overlay === undefined ? plannedEvents(snap) : applyOverlay(snap, overlay, tripIndex);
        const windowEnd = query.departAfter + query.windowS;

        // 1. Pass 1 equals the exhaustive reference (official rules).
        const ctx: { -readonly [K in keyof TransferContext]: TransferContext[K] } = {
          complexIdx: 0,
          fromPlatformIdx: 0,
          toPlatformIdx: 0,
          profile,
          at: 0,
          inboundTripIdx: -1,
          onwardTripIdx: -1,
        };
        const official = (
          from: number,
          to: number,
          inTrip: number,
          outTrip: number,
          at: number,
        ) => {
          Object.assign(ctx, {
            complexIdx: snap.platforms[from]!.complexIdx,
            fromPlatformIdx: from,
            toPlatformIdx: to,
            at,
            inboundTripIdx: inTrip,
            onwardTripIdx: outTrip,
          });
          return models.conservative.neededSeconds(ctx);
        };
        const complexIdx = (id: string) => snap.complexes.findIndex((x) => x.id === id);
        const reference = referenceFront(
          snap,
          ev,
          official,
          complexIdx(query.from),
          complexIdx(query.to),
          query.departAfter,
          windowEnd,
          Math.max(1, query.maxTransfers + 1),
        );
        const pass1 = paretoFront(
          plan.pass1.filter((j) => j.dep <= windowEnd).map((j) => [j.dep, j.arr, j.transfers + 1]),
        );
        expect(pass1).toEqual(reference);

        // 2. Pass 2 is never worse than pass 1.
        for (const j1 of plan.pass1.filter((j) => j.dep <= windowEnd)) {
          expect(plan.pass2.some((j2) => dominates(j2, j1, false, windowEnd))).toBe(true);
        }
        const inWindow2 = plan.pass2.filter((j) => j.dep <= windowEnd).map((j) => j.arr);
        const inWindow1 = plan.pass1.filter((j) => j.dep <= windowEnd).map((j) => j.arr);
        if (inWindow1.length > 0) {
          expect(Math.min(...inWindow2)).toBeLessThanOrEqual(Math.min(...inWindow1));
        }

        // 3. Every emitted itinerary is well formed and every transfer fits.
        for (const it of [...baseline, ...aggressive]) {
          expect(it.legs[0]?.kind).toBe('ride');
          expect(it.legs.at(-1)?.kind).toBe('ride');
          expect(it.transfers).toBeLessThanOrEqual(c.maxTransfers);
          expect(it.departure).toBeGreaterThanOrEqual(query.departAfter);
          expect(it.departure).toBeLessThanOrEqual(windowEnd);
          let tight = 0;
          it.legs.forEach((leg, i) => {
            if (leg.kind === 'ride') {
              const trip = snap.trips[leg.tripIdx]!;
              const events = Array.from({ length: trip.eventCount }, (_, k) => trip.firstEvent + k);
              // A trip may call at one platform twice (a loop): take the boarding event that
              // has a matching alighting event after it.
              const alightAfter = (b: number) =>
                events.find(
                  (e) =>
                    e > b &&
                    ev.arrival[e] === leg.arrival &&
                    snap.events.platformIdx[e] === leg.to.plannedIdx &&
                    ev.dropOff[e] === 0,
                );
              const board = events.find(
                (e) =>
                  ev.departure[e] === leg.departure &&
                  snap.events.platformIdx[e] === leg.from.plannedIdx &&
                  ev.pickup[e] === 0 &&
                  alightAfter(e) !== undefined,
              );
              const alight = board === undefined ? undefined : alightAfter(board);
              expect(board).toBeDefined();
              expect(alight).toBeDefined();
              expect(ev.pickup[board!]).toBe(0);
              expect(ev.dropOff[alight!]).toBe(0);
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
            const from = leg.from.actualIdx ?? leg.from.plannedIdx;
            const to = leg.to.actualIdx ?? leg.to.plannedIdx;
            const legCtx: TransferContext = {
              complexIdx: leg.complexIdx,
              fromPlatformIdx: from,
              toPlatformIdx: to,
              profile,
              at: before.arrival,
              inboundTripIdx: leg.inboundTripIdx,
              onwardTripIdx: leg.onwardTripIdx,
            };
            const conservative = models.conservative.estimate(legCtx);
            const personal = models.aggressive.estimate(legCtx);
            expect(leg.conservativeNeededS).toBe(conservative?.seconds ?? null);
            // Fixed terms are never reduced: alight + gates + door lead (if respected) + reserve.
            if (leg.needed.assumptions[0] === BEST_DOOR_ASSUMPTION) {
              const b = leg.needed.breakdown;
              const lead = c.respectDoorCloseLead ? doorLeadS(snap.modes, after.mode as Mode) : 0;
              expect(b.doorLead).toBe(lead);
              expect(b.alight).toBe(profile.alightS);
              expect(b.reserve).toBe(profile.personalReserveS);
              expect(leg.needed.seconds).toBeGreaterThanOrEqual(
                profile.alightS + b.gates + lead + profile.personalReserveS - 1e-9,
              );
            }
            if (it.kind === 'baseline') {
              expect(conservative).not.toBeNull();
              expect(conservative!.seconds).toBeLessThanOrEqual(leg.availableS);
              expect(leg.tight).toBe(false);
            }
            if (leg.tight) {
              tight++;
              expect(personal!.seconds).toBeLessThanOrEqual(leg.availableS + 1e-9);
              expect(conservative === null || conservative.seconds > leg.availableS).toBe(true);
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
      }),
      { numRuns: 1000 },
    );
  }, 180_000);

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
