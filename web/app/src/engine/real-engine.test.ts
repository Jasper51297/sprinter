import type { RealtimeOverlay, TripUpdate } from '@sprinter/contracts';
import {
  createEngine,
  createRiskModel,
  createTransferModels,
  stubRiskModel,
  type Engine,
  type Epoch,
  type Itinerary,
  type Query,
  type SearchResult,
  type TransferLeg,
  type TransferModels,
} from '@sprinter/engine';
import { network } from '@sprinter/engine/testing';
import { describe, expect, it, vi } from 'vitest';
import type { OverlayPick, OverlaySource } from '../data/overlay.ts';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import type { DataStatus } from './api.ts';
import { buildLookup } from './lookup.ts';
import { createRealAppEngine } from './real-engine.ts';

const net = network()
  .station('ut', 'Utrecht Centraal', ['5a', '11a'])
  .station('asd', 'Amsterdam Centraal', ['4'])
  .trip('IC 3567', [
    ['ut', '5a', '14:31', '14:33'],
    ['asd', '4', '15:00'],
  ])
  .build();

const status: DataStatus = {
  demo: false,
  snapshotId: 'dsl',
  timetable: { source: 'network', builtAt: 0, validFrom: 0, validTo: 0, serviceDates: [] },
  stations: { source: 'missing', builtAt: null },
  delays: { source: 'missing', builtAt: null },
  doorCloseLeadS: { rail: 20 },
  attribution: [],
};

describe('createRealAppEngine (plug-in point for the real engine)', () => {
  it('serves stations from the snapshot and searches through the engine contract', async () => {
    const estimate = vi.fn(() => null);
    const models: TransferModels = {
      conservative: { kind: 'conservative', estimate: () => null },
      aggressive: { kind: 'aggressive', estimate },
    };
    const engine = createEngine(net.snapshot, models, stubRiskModel);
    const app = createRealAppEngine({
      snapshot: net.snapshot,
      engine,
      transferModels: models,
      status,
    });
    expect((await app.stations()).map((s) => s.name)).toEqual([
      'Amsterdam Centraal',
      'Utrecht Centraal',
    ]);
    expect(await app.status()).toBe(status);
    const view = await app.search({
      from: 'stoparea:ut',
      to: 'stoparea:asd',
      departAfter: net.time('14:00'),
      windowS: 3600,
      profile: DEFAULT_PROFILES.brisk,
      maxTransfers: 2,
    });
    // The real engine finds the one direct train; with no transfer there is nothing to bet on.
    expect(view.result.baseline).toHaveLength(1);
    expect(view.result.baseline[0]).toMatchObject({ transfers: 0, kind: 'baseline' });
    expect(view.result.aggressive).toEqual([]);

    await app.reestimate({
      complexIdx: 0,
      fromPlatformIdx: net.platformIdx('ut', '5a'),
      toPlatformCode: '11A',
      inboundTripIdx: 0,
      onwardTripIdx: 0,
      at: 0,
      profile: DEFAULT_PROFILES.brisk,
    });
    expect(estimate).toHaveBeenCalledWith(
      expect.objectContaining({ toPlatformIdx: net.platformIdx('ut', '11a') }),
    );
    expect(
      await app.reestimate({
        complexIdx: 0,
        fromPlatformIdx: 0,
        toPlatformCode: '99',
        inboundTripIdx: 0,
        onwardTripIdx: 0,
        at: 0,
        profile: DEFAULT_PROFILES.brisk,
      }),
    ).toBeNull();
  });

  it('names exactly the stations, platforms and trips an itinerary mentions', () => {
    const tripIdx = net.tripIdx('IC 3567');
    const it: Itinerary = {
      kind: 'baseline',
      legs: [
        {
          kind: 'ride',
          tripIdx,
          tripId: 'IC 3567@20261211',
          trainNumber: '3567',
          mode: 'rail',
          from: { plannedIdx: net.platformIdx('ut', '5a'), actualIdx: null, confirmed: false },
          to: { plannedIdx: net.platformIdx('asd', '4'), actualIdx: null, confirmed: false },
          departure: net.time('14:33'),
          arrival: net.time('15:00'),
        },
      ],
      departure: net.time('14:33'),
      arrival: net.time('15:00'),
      transfers: 0,
      worstSlackBand: 0,
      savingS: null,
      bet: null,
      label: 'baseline',
    };
    const result: SearchResult = {
      baseline: [it],
      aggressive: [],
      diagnostics: { runs: 1, rounds: 1, labels: 1 },
    };
    const lookup = buildLookup(net.snapshot, result);
    expect(Object.keys(lookup.complexes)).toHaveLength(2);
    expect(lookup.platforms[net.platformIdx('ut', '5a')]?.code).toBe('5a');
    expect(lookup.platforms[net.platformIdx('ut', '11a')]).toBeUndefined();
    expect(lookup.trips[tripIdx]).toEqual({
      id: 'IC 3567@20261211',
      trainNumber: '3567',
      product: 'IC',
      headsign: null,
      mode: 'rail',
      serviceDate: '20261211',
    });
  });
});

/**
 * a ──IC 1 07:59──▶ hub 5 08:03     hub 14 08:05 ──IC 2──▶ b 08:40 (tight: 2 min, the bet)
 * a ──IC 4 08:10──▶ hub 5 08:14     hub 14 08:20 ──IC 3──▶ b 08:55 (baseline; the bet's fallback)
 *                                   hub 14 08:35 ──IC 5──▶ b 09:10
 */
describe('createRealAppEngine with a realtime overlay', () => {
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
    .trip('IC 3', [
      ['hub', '14', '08:20'],
      ['b', '1', '08:55'],
    ])
    .trip('IC 4', [
      ['a', '1', '08:10'],
      ['hub', '5', '08:14'],
    ])
    .trip('IC 5', [
      ['hub', '14', '08:35'],
      ['b', '1', '09:10'],
    ])
    .build();
  const models = createTransferModels(hub.snapshot, hub.stations);
  const engine = createEngine(hub.snapshot, models, createRiskModel(hub.snapshot));
  const NOW = hub.time('07:55');
  const query: Query = {
    from: 'stoparea:a',
    to: 'stoparea:b',
    departAfter: NOW,
    windowS: 3600,
    profile: DEFAULT_PROFILES.running,
    maxTransfers: 2,
  };
  const tripId = (label: string) => hub.snapshot.trips[hub.tripIdx(label)]!.id;
  const overlayOf = (trips: TripUpdate[]): RealtimeOverlay => ({
    format_version: 1,
    as_of: NOW - 30,
    snapshot_id: 'dsl',
    sources: [],
    trips,
  });
  const fixed = (overlay: RealtimeOverlay | null): OverlaySource & { calls: Epoch[] } => {
    const calls: Epoch[] = [];
    const pick: OverlayPick =
      overlay === null
        ? { overlay: null, status: { kind: 'planned', reason: 'offline' } }
        : {
            overlay,
            status: { kind: 'live', asOf: overlay.as_of, ageS: 30, notRefreshed: null },
          };
    return {
      calls,
      current: (now) => {
        calls.push(now);
        return Promise.resolve(pick);
      },
    };
  };
  const appWith = (overlays: OverlaySource, eng: Engine = engine) =>
    createRealAppEngine({
      snapshot: hub.snapshot,
      engine: eng,
      transferModels: models,
      status,
      overlays,
    });
  const fallbackArrival = (it: Itinerary | undefined) =>
    it?.legs.find((l): l is TransferLeg => l.kind === 'transfer' && l.tight)?.fallback?.arrival;

  it('plans with planned times when there is no overlay, and says why', async () => {
    const view = await appWith(fixed(null)).search(query, { now: NOW });
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'offline' });
    expect(view.result.baseline.map((b) => b.arrival)).toEqual([hub.time('08:55')]);
    expect(view.result.aggressive.map((b) => b.arrival)).toEqual([hub.time('08:40')]);
    expect(fallbackArrival(view.result.aggressive[0])).toBe(hub.time('08:55'));
  });

  it('applies the overlay to both passes: a delayed train changes the result', async () => {
    const late = overlayOf([
      {
        trip_id: tripId('IC 2'),
        cancelled: false,
        stops: [
          {
            seq: 2,
            arrival_delay_s: 300,
            departure_delay_s: null,
            actual_platform_code: null,
            skipped: false,
          },
        ],
      },
    ]);
    const source = fixed(late);
    const view = await appWith(source).search(query, { now: NOW });
    expect(source.calls).toEqual([NOW]);
    expect(view.realtime).toMatchObject({ kind: 'live', ageS: 30 });
    expect(view.result.aggressive.map((b) => b.arrival)).toEqual([hub.time('08:45')]);
  });

  it('applies the overlay to the fallbacks too: a cancelled fallback train moves it later', async () => {
    const cancelled = overlayOf([{ trip_id: tripId('IC 3'), cancelled: true, stops: [] }]);
    const view = await appWith(fixed(cancelled)).search(query, { now: NOW });
    // Pass 1 loses IC 3 as well: the official-style option becomes IC 4 → IC 5.
    expect(view.result.baseline.map((b) => b.arrival)).toEqual([hub.time('09:10')]);
    expect(fallbackArrival(view.result.aggressive[0])).toBe(hub.time('09:10'));
  });

  it('asks for no overlay without a clock', async () => {
    const source = fixed(overlayOf([]));
    const view = await appWith(source).search(query);
    expect(source.calls).toEqual([]);
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'not-requested' });
  });

  it('never fails a search because of the overlay: it plans again without it', async () => {
    const overlay = overlayOf([]);
    const picky: Engine = {
      search: (q, o) => {
        if (o !== undefined) {
          throw new Error('engine could not use this overlay');
        }
        return engine.search(q);
      },
      fallbackFrom: engine.fallbackFrom.bind(engine),
      explainTransfer: engine.explainTransfer.bind(engine),
    };
    const view = await appWith(fixed(overlay), picky).search(query, { now: NOW });
    expect(view.realtime).toEqual({ kind: 'planned', reason: 'unavailable' });
    expect(view.result.baseline).toHaveLength(1);
  });
});
