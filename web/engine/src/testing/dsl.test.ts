import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { SnapshotManifest } from '@sprinter/contracts';
import { TEST_MODE_CONFIG, daysFromCivil, gtfsSeconds, network, serviceDayOrigin } from './dsl.ts';

const SAMPLE = new URL('../../../../data/fixtures/snapshots/contract-sample/', import.meta.url);
const sampleExpected = JSON.parse(readFileSync(new URL('expected.json', SAMPLE), 'utf8')) as {
  event_arrivals: number[];
};
const sampleManifest = JSON.parse(
  readFileSync(new URL('manifest.json', SAMPLE), 'utf8'),
) as SnapshotManifest;

describe('time helpers', () => {
  it('count days like the proleptic Gregorian calendar', () => {
    expect(daysFromCivil(1970, 1, 1)).toBe(0);
    expect(daysFromCivil(2000, 3, 1)).toBe(11017);
    expect(daysFromCivil(1969, 12, 31)).toBe(-1);
  });

  it('agree with Python on absolute times (cross-language check)', () => {
    // Python's sample has train 3570 arriving at 14:34 on 20261211 (event row 2).
    const ts = serviceDayOrigin('20261211', 1) + gtfsSeconds('14:34');
    expect(ts).toBe(sampleExpected.event_arrivals[2]);
  });

  it('parse GTFS times beyond midnight and reject nonsense', () => {
    expect(gtfsSeconds('25:10')).toBe(90600);
    expect(gtfsSeconds('00:00:30')).toBe(30);
    expect(() => gtfsSeconds('14.31')).toThrow(/not a GTFS time/);
    expect(() => serviceDayOrigin('2026-12-11', 1)).toThrow(/YYYYMMDD/);
  });

  it('use the same mode settings as config/modes.yaml', () => {
    const enabled = sampleManifest.modes.modes.filter((m) => m.enabled);
    const strip = <T extends { source_note: string }>(m: T) => ({ ...m, source_note: '' });
    expect(TEST_MODE_CONFIG.modes.map(strip)).toEqual(enabled.map(strip));
    expect(TEST_MODE_CONFIG.cross_mode_change_s).toBe(sampleManifest.modes.cross_mode_change_s);
  });
});

describe('network builder', () => {
  const net = network()
    .station('ut', 'Utrecht Centraal', ['5a', '11a'], { standardChangeS: 240 })
    .station('asd', 'Amsterdam Centraal', ['4', null])
    .station('asdz', 'Amsterdam Zuid', [null])
    .trip('IC 3567', [
      ['ut', '5a', '23:50', '23:52'],
      ['asd', '4', '24:17'],
    ])
    .trip('IC 3570', [
      ['ut', '11a', '14:34'],
      ['asd', '4', '15:00'],
    ])
    .trip('M52 1', [
      ['asd', null, '24:25'],
      ['asdz', null, '24:37'],
    ])
    .walk('ut', '5a', '11a', { horizontal_m: 120, stairs_down_rise_m: 6, stairs_up_rise_m: 6 })
    .rule('ut', '5a', '11a', 2, { minS: 180 })
    .rule('asd', '4', null, 3, { fromTrip: 'IC 3567', toTrip: 'M52 1' })
    .build();
  const { snapshot } = net;

  it('creates complexes and platforms with string codes and metro without codes', () => {
    expect(snapshot.complexes.map((c) => c.id)).toEqual([
      'stoparea:ut',
      'stoparea:asd',
      'stoparea:asdz',
    ]);
    expect(snapshot.complexes[0]!.standardChangeS).toBe(240);
    expect(snapshot.platforms.map((p) => p.id)).toEqual([
      'ut-5a',
      'ut-11a',
      'asd-4',
      'asd-m',
      'asdz-m',
    ]);
    expect(snapshot.platforms[net.platformIdx('asd', null)]!.mode).toBe('metro');
  });

  it('builds trips with train numbers, routes and grouped stop events', () => {
    expect(snapshot.trips.map((t) => t.trainNumber)).toEqual(['3567', '3570', null]);
    expect(snapshot.routes.map((r) => r.id)).toEqual(['R_IC_rail', 'R_M52_metro']);
    const t = snapshot.trips[net.tripIdx('IC 3570')]!;
    expect(t.firstEvent).toBe(2);
    expect(snapshot.events.platformIdx[t.firstEvent]).toBe(net.platformIdx('ut', '11a'));
    expect(snapshot.events.length).toBe(6);
    expect(snapshot.serviceDates).toEqual(['20261211']);
  });

  it('handles times past midnight and blocks boarding at the last stop', () => {
    const last = snapshot.trips[0]!.firstEvent + 1;
    expect(snapshot.events.arrival[last]).toBe(net.time('24:17'));
    expect(net.time('24:17') - net.time('23:52')).toBe(25 * 60);
    expect(snapshot.events.pickup[last]).toBe(1);
    expect(snapshot.events.dropOff[0]).toBe(1);
  });

  it('records change rules, with trip-specific ones resolved to indices', () => {
    expect(snapshot.changeRules[0]).toMatchObject({ transferType: 2, minTransferTimeS: 180 });
    expect(snapshot.changeRules[1]).toMatchObject({
      transferType: 3,
      fromTripIdx: 0,
      toTripIdx: 2,
    });
  });

  it('emits station artefacts for stations with walks only', () => {
    expect([...net.stations.keys()]).toEqual(['stoparea:ut']);
    const ut = net.stations.get('stoparea:ut')!;
    expect(ut.pairs[0]!.paths[0]!.horizontal_m).toBe(120);
    expect(ut.pairs[0]!.paths[0]!.geometry).toBe('heuristic');
  });

  it('rejects mistakes in the description', () => {
    expect(() => network().station('a', 'A', ['1']).station('a', 'A', ['1'])).toThrow(/twice/);
    expect(() =>
      network()
        .station('a', 'A', ['1'])
        .trip('X 1', [
          ['a', '1', '10:00'],
          ['a', '1', '10:05'],
        ])
        .trip('X 1', [
          ['a', '1', '11:00'],
          ['a', '1', '11:05'],
        ]),
    ).toThrow(/twice/);
    expect(() => network().trip('X 1', [['a', '1', '10:00']])).toThrow(/at least 2/);
    const backwards = network()
      .station('a', 'A', ['1'])
      .trip('X 1', [
        ['a', '1', '10:00'],
        ['a', '1', '09:00'],
      ]);
    expect(() => backwards.build()).toThrow(/backwards/);
    const unknownPlatform = network()
      .station('a', 'A', ['1'])
      .trip('X 1', [
        ['a', '1', '10:00'],
        ['a', '2', '10:05'],
      ]);
    expect(() => unknownPlatform.build()).toThrow(/unknown platform 'a-2'/);
    expect(() => net.tripIdx('nope')).toThrow(/unknown trip/);
  });

  it('builds an empty network without failing', () => {
    const empty = network().build();
    expect(empty.snapshot.trips).toHaveLength(0);
    expect(empty.snapshot.validFrom).toBe(0);
  });
});
