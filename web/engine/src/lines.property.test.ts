/**
 * Property test over random *lines*: fixed platform sequences run by several trains each, so
 * trains share patterns and an earlier train of a line competes with a later one (the case the
 * second review found under-tested). With train-specific official rules, calibration that
 * changes at the 09:00 peak boundary, realtime overlays and both whistle settings:
 * - pass 1 equals the exhaustive reference exactly (departure, arrival, rides);
 * - pass 2 finds every earliest arrival of the exhaustive reference under its own rule
 *   (personal or official);
 * - every emitted transfer fits.
 * Based on the reviewer's lines.ts and p2ref.ts.
 */
import fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import type { RealtimeOverlay } from '@sprinter/contracts';
import type { CalibrationState, ProfileId, Query, TransferContext } from './contracts.ts';
import { SprinterEngine } from './engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { applyOverlay, plannedEvents } from './realtime/overlay.ts';
import { createRiskModel } from './risk/index.ts';
import { network, type DslStop } from './testing/dsl.ts';
import { paretoFront, referenceFront } from './testing/reference.ts';
import { createTransferModels } from './transfer/index.ts';

const STATIONS = 5;

const arbLine = fc.record({
  stops: fc.array(
    fc.record({
      st: fc.nat(STATIONS - 1),
      pl: fc.nat(2),
      travel: fc.integer({ min: 60, max: 600 }),
      dwell: fc.integer({ min: 0, max: 90 }),
    }),
    { minLength: 2, maxLength: 4 },
  ),
  // Trains of a line close together around the 09:00 peak boundary, where a calibration that
  // differs per time bucket can make a later train's change quicker than an earlier one's.
  first: fc.integer({ min: 8 * 3600 + 1800, max: 9 * 3600 + 300 }),
  trips: fc.array(
    fc.record({ gap: fc.integer({ min: 0, max: 200 }), slow: fc.integer({ min: 0, max: 120 }) }),
    { minLength: 1, maxLength: 4 },
  ),
});

const arbCase = fc.record({
  lines: fc.array(arbLine, { minLength: 4, maxLength: 9 }),
  rules: fc.array(
    fc.record({
      st: fc.nat(STATIONS - 1),
      from: fc.nat(2),
      to: fc.nat(2),
      type: fc.constantFrom(0, 1, 2, 3) as fc.Arbitrary<0 | 1 | 2 | 3>,
      minS: fc.integer({ min: 0, max: 400 }),
      fromTrip: fc.option(fc.nat(30), { freq: 4 }),
      toTrip: fc.option(fc.nat(30), { freq: 3 }),
    }),
    { maxLength: 10 },
  ),
  walks: fc.array(
    fc.record({
      st: fc.nat(STATIONS - 1),
      from: fc.nat(2),
      to: fc.nat(2),
      h: fc.integer({ min: 5, max: 300 }),
    }),
    { maxLength: 8 },
  ),
  calibration: fc.option(
    fc.record({
      alpha: fc.integer({ min: 50, max: 150 }),
      // Per pair a peak and an off-peak correction; mostly slower in the peak.
      pairs: fc.array(
        fc.record({
          st: fc.nat(STATIONS - 1),
          from: fc.nat(2),
          to: fc.nat(2),
          peak: fc.integer({ min: -60, max: 300 }),
          offpeak: fc.integer({ min: -60, max: 60 }),
        }),
        { maxLength: 12 },
      ),
    }),
    { freq: 4 },
  ),
  overlay: fc.option(
    fc.array(
      fc.record({
        trip: fc.nat(30),
        cancelled: fc.integer({ min: 0, max: 9 }).map((v) => v === 0),
        stops: fc.array(
          fc.record({
            pos: fc.nat(3),
            d: fc.option(fc.integer({ min: -60, max: 600 })),
            skipped: fc.integer({ min: 0, max: 9 }).map((v) => v < 2),
            pl: fc.option(fc.nat(2)),
          }),
          { maxLength: 2 },
        ),
      }),
      { maxLength: 6 },
    ),
  ),
  profile: fc.constantFrom<ProfileId>('relaxed', 'brisk', 'running', 'sprint'),
  respect: fc.boolean(),
  from: fc.nat(STATIONS - 1),
  to: fc.nat(STATIONS - 1),
  start: fc.integer({ min: 8 * 3600, max: 9 * 3600 }),
  window: fc.integer({ min: 600, max: 5400 }),
  maxTransfers: fc.constantFrom(1, 2, 3),
});

const hhmmss = (s: number) =>
  [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
    .map((v) => String(v).padStart(2, '0'))
    .join(':');

describe('engine properties (random lines with several trains each)', () => {
  it('pass 1 = reference, pass 2 ⊇ its reference, every transfer fits', () => {
    fc.assert(
      fc.property(arbCase, (c) => {
        const b = network();
        for (let s = 0; s < STATIONS; s++) b.station(`s${s}`, `S${s}`, ['1', '2', '3']);
        const labels: string[] = [];
        const firsts: number[] = [];
        const lasts: number[] = [];
        c.lines.forEach((line, li) => {
          const seq: (typeof line.stops)[number][] = [];
          for (const s of line.stops) {
            if (seq.length === 0 || seq[seq.length - 1]!.st !== s.st) seq.push(s);
          }
          if (seq.length < 2) return;
          firsts.push(seq[0]!.st);
          lasts.push(seq[seq.length - 1]!.st);
          let t0 = line.first;
          line.trips.forEach((tr, ti) => {
            t0 += tr.gap;
            let t = t0;
            const stops: DslStop[] = seq.map((s, i) => {
              const arr = t;
              const dep = i === 0 ? t : t + s.dwell;
              t = dep + s.travel + tr.slow;
              return [`s${s.st}`, String(s.pl + 1), hhmmss(arr), hhmmss(dep)];
            });
            const label = `IC ${li * 10 + ti + 1}`;
            b.trip(label, stops);
            labels.push(label);
          });
        });
        fc.pre(labels.length >= 2);
        for (const r of c.rules) {
          const o: { minS?: number; fromTrip?: string; toTrip?: string } = {};
          if (r.type === 2) o.minS = r.minS;
          if (r.fromTrip !== null) o.fromTrip = labels[r.fromTrip % labels.length]!;
          if (r.toTrip !== null) o.toTrip = labels[r.toTrip % labels.length]!;
          b.rule(`s${r.st}`, String(r.from + 1), String(r.to + 1), r.type, o);
        }
        for (const w of c.walks) {
          b.walk(`s${w.st}`, String(w.from + 1), String(w.to + 1), {
            horizontal_m: w.h,
            geometry: 'osm',
          });
        }
        const net = b.build();
        const snap = net.snapshot;
        const origin = firsts[c.from % firsts.length]!;
        const destination = lasts[(c.to + 1) % lasts.length]!;
        fc.pre(origin !== destination);

        const calibration: CalibrationState | undefined =
          c.calibration === null
            ? undefined
            : {
                version: 1,
                personal: Object.fromEntries(
                  (['relaxed', 'brisk', 'running', 'sprint'] as const).map((id) => [
                    id,
                    { alpha: c.calibration!.alpha / 100, n: 5 },
                  ]),
                ) as CalibrationState['personal'],
                pairs: Object.fromEntries(
                  c.calibration.pairs.flatMap((p) => {
                    const key = `stoparea:s${p.st}|s${p.st}-${p.from + 1}|s${p.st}-${p.to + 1}|`;
                    return [
                      [`${key}weekday-peak`, { betaS: p.peak, sigmaS: 5, n: 3 }],
                      [`${key}weekday-offpeak`, { betaS: p.offpeak, sigmaS: 5, n: 3 }],
                    ];
                  }),
                ),
              };
        const overlay: RealtimeOverlay | undefined =
          c.overlay === null
            ? undefined
            : {
                format_version: 1,
                as_of: 0,
                snapshot_id: 'dsl',
                sources: [],
                trips: c.overlay.map((u) => {
                  const trip = snap.trips[net.tripIdx(labels[u.trip % labels.length]!)]!;
                  return {
                    trip_id: trip.id,
                    cancelled: u.cancelled,
                    stops: u.stops.map((s) => ({
                      seq: (s.pos % trip.eventCount) + 1,
                      arrival_delay_s: s.d,
                      departure_delay_s: s.d,
                      skipped: s.skipped,
                      actual_platform_code: s.pl === null ? null : String(s.pl + 1),
                    })),
                  };
                }),
              };

        const models = createTransferModels(snap, net.stations, calibration);
        const engine = new SprinterEngine(
          snap,
          models,
          createRiskModel(snap, undefined, calibration),
        );
        const profile = { ...DEFAULT_PROFILES[c.profile], respectDoorCloseLead: c.respect };
        const query: Query = {
          from: `stoparea:s${origin}`,
          to: `stoparea:s${destination}`,
          departAfter: net.time(hhmmss(c.start)),
          windowS: c.window,
          profile,
          maxTransfers: c.maxTransfers,
        };
        const plan = engine.plan(query, overlay);
        const tripIndex = new Map(snap.trips.map((t, i) => [t.id, i]));
        const ev =
          overlay === undefined ? plannedEvents(snap) : applyOverlay(snap, overlay, tripIndex);
        const windowEnd = query.departAfter + query.windowS;

        const ctx: { -readonly [K in keyof TransferContext]: TransferContext[K] } = {
          complexIdx: 0,
          fromPlatformIdx: 0,
          toPlatformIdx: 0,
          profile,
          at: 0,
          inboundTripIdx: -1,
          onwardTripIdx: -1,
        };
        const official = (from: number, to: number, i: number, o: number, at: number) => {
          Object.assign(ctx, {
            complexIdx: snap.platforms[from]!.complexIdx,
            fromPlatformIdx: from,
            toPlatformIdx: to,
            at,
            inboundTripIdx: i,
            onwardTripIdx: o,
          });
          return models.conservative.neededSeconds(ctx);
        };
        const personalOrOfficial = (from: number, to: number, i: number, o: number, at: number) => {
          const cc = official(from, to, i, o, at);
          const p = models.aggressive.neededSeconds(ctx);
          return p === null ? cc : cc === null ? p : Math.min(p, cc);
        };
        const rides = c.maxTransfers + 1;
        const o = snap.complexes.findIndex((x) => x.id === query.from);
        const d = snap.complexes.findIndex((x) => x.id === query.to);

        const reference1 = referenceFront(
          snap,
          ev,
          official,
          o,
          d,
          query.departAfter,
          windowEnd,
          rides,
        );
        const pass1 = paretoFront(
          plan.pass1.filter((j) => j.dep <= windowEnd).map((j) => [j.dep, j.arr, j.transfers + 1]),
        );
        expect(pass1).toEqual(reference1);

        const reference2 = referenceFront(
          snap,
          ev,
          personalOrOfficial,
          o,
          d,
          query.departAfter,
          windowEnd,
          rides,
        );
        for (const [dep, arr, r] of reference2) {
          expect(
            plan.pass2.some(
              (j) => j.dep <= windowEnd && j.dep >= dep && j.arr <= arr && j.transfers + 1 <= r,
            ),
          ).toBe(true);
        }

        for (const it of [...plan.result.baseline, ...plan.result.aggressive]) {
          for (const leg of it.legs) {
            if (leg.kind === 'transfer') {
              expect(leg.needed.seconds).toBeLessThanOrEqual(leg.availableS + 1e-9);
            }
          }
        }
      }),
      { numRuns: 1500 },
    );
  }, 180_000);

  it('two trains of one line around 09:00 with a time-of-day calibration (finding 1 family)', () => {
    fc.assert(
      fc.property(
        fc.record({
          arrive: fc.integer({ min: 8 * 3600 + 57 * 60, max: 9 * 3600 + 60 }),
          gap: fc.integer({ min: 0, max: 180 }),
          onward: fc.integer({ min: 0, max: 300 }),
          peak: fc.integer({ min: 0, max: 300 }),
          offpeak: fc.integer({ min: -60, max: 60 }),
          walk: fc.integer({ min: 5, max: 200 }),
          profile: fc.constantFrom<ProfileId>('relaxed', 'brisk', 'running', 'sprint'),
          respect: fc.boolean(),
        }),
        (c) => {
          const a10 = c.arrive;
          const a20 = a10 + c.gap;
          const net = network()
            .station('o', 'O', ['1'])
            .station('x', 'X', ['1', '2'])
            .station('b', 'B', ['1', '2'])
            .station('d', 'D', ['1'])
            .trip('IC 1', [
              ['o', '1', hhmmss(a10 - 1200)],
              ['x', '2', hhmmss(a10 - 600)],
            ])
            .trip('IC 10', [
              ['x', '1', hhmmss(a10 - 540)],
              ['b', '1', hhmmss(a10)],
            ])
            .trip('IC 20', [
              ['x', '1', hhmmss(a10 - 540 + c.gap)],
              ['b', '1', hhmmss(a20)],
            ])
            .trip('IC 30', [
              ['b', '2', hhmmss(a20 + c.onward)],
              ['d', '1', hhmmss(a20 + c.onward + 1200)],
            ])
            .walk('b', '1', '2', { horizontal_m: c.walk, geometry: 'osm' })
            .walk('x', '2', '1', { horizontal_m: 30, geometry: 'osm' })
            .build();
          const snap = net.snapshot;
          const calibration: CalibrationState = {
            version: 1,
            personal: {} as CalibrationState['personal'],
            pairs: {
              'stoparea:b|b-1|b-2|weekday-peak': { betaS: c.peak, sigmaS: 5, n: 10 },
              'stoparea:b|b-1|b-2|weekday-offpeak': { betaS: c.offpeak, sigmaS: 5, n: 10 },
            },
          };
          const models = createTransferModels(snap, net.stations, calibration);
          const engine = new SprinterEngine(snap, models, createRiskModel(snap));
          const profile = { ...DEFAULT_PROFILES[c.profile], respectDoorCloseLead: c.respect };
          const query: Query = {
            from: 'stoparea:o',
            to: 'stoparea:d',
            departAfter: net.time(hhmmss(a10 - 1500)),
            windowS: 3600,
            profile,
            maxTransfers: 3,
          };
          const plan = engine.plan(query);
          const ctx: { -readonly [K in keyof TransferContext]: TransferContext[K] } = {
            complexIdx: 0,
            fromPlatformIdx: 0,
            toPlatformIdx: 0,
            profile,
            at: 0,
            inboundTripIdx: -1,
            onwardTripIdx: -1,
          };
          const personalOrOfficial = (
            from: number,
            to: number,
            i: number,
            o: number,
            at: number,
          ) => {
            Object.assign(ctx, {
              complexIdx: snap.platforms[from]!.complexIdx,
              fromPlatformIdx: from,
              toPlatformIdx: to,
              at,
              inboundTripIdx: i,
              onwardTripIdx: o,
            });
            const cc = models.conservative.neededSeconds(ctx);
            const p = models.aggressive.neededSeconds(ctx);
            return p === null ? cc : cc === null ? p : Math.min(p, cc);
          };
          const windowEnd = query.departAfter + query.windowS;
          const reference2 = referenceFront(
            snap,
            plannedEvents(snap),
            personalOrOfficial,
            0,
            3,
            query.departAfter,
            windowEnd,
            4,
          );
          for (const [dep, arr, r] of reference2) {
            expect(
              plan.pass2.some(
                (j) => j.dep <= windowEnd && j.dep >= dep && j.arr <= arr && j.transfers + 1 <= r,
              ),
            ).toBe(true);
          }
        },
      ),
      { numRuns: 1500 },
    );
  }, 180_000);
});
