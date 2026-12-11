import {
  createEngine,
  stubRiskModel,
  type Itinerary,
  type SearchResult,
  type TransferModels,
} from '@sprinter/engine';
import { network } from '@sprinter/engine/testing';
import { describe, expect, it, vi } from 'vitest';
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
  timetable: { source: 'network', builtAt: 0, validFrom: 0, validTo: 0 },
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
