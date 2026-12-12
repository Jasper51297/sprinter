/**
 * Cross-language contract test: Python (sprinter_data.snapshot.sample) wrote these bytes;
 * TypeScript must read back exactly what Python meant (expected.json, computed from the source
 * rows, never from Arrow).
 */
import { readFileSync } from 'node:fs';
import { Int32, Table, Utf8, tableToIPC, vectorFromArray } from 'apache-arrow';
import { describe, expect, it } from 'vitest';
import type { SnapshotManifest } from '@sprinter/contracts';
import {
  asMode,
  asTransferType,
  checkEventCoverage,
  checkStopTypes,
  decodeSnapshot,
  SnapshotFormatError,
} from './decode.ts';

const DIR = new URL('../../../../data/fixtures/snapshots/contract-sample/', import.meta.url);
const manifest = JSON.parse(
  readFileSync(new URL('manifest.json', DIR), 'utf8'),
) as SnapshotManifest;
const expected = JSON.parse(readFileSync(new URL('expected.json', DIR), 'utf8')) as {
  row_counts: Record<string, number>;
  platform_codes: (string | null)[];
  standard_change_s: number[];
  train_numbers: (string | null)[];
  event_arrivals: number[];
  event_departures: number[];
  change_rule_from_trip: number[];
  ic3567_arrival_asd_local: string;
};
const files = Object.fromEntries(
  manifest.files.map((f) => [f.file, new Uint8Array(readFileSync(new URL(f.file, DIR)))]),
);

function localIso(epoch: number): string {
  const parts = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Europe/Amsterdam',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(epoch * 1000));
  return `${parts.replace(' ', 'T')}+01:00`;
}

describe('decodeSnapshot on the Python-written contract sample', () => {
  const snap = decodeSnapshot(manifest, files);

  it('reads every table with the right row counts', () => {
    expect(snap.complexes).toHaveLength(expected.row_counts['complexes']!);
    expect(snap.platforms).toHaveLength(expected.row_counts['platforms']!);
    expect(snap.routes).toHaveLength(expected.row_counts['routes']!);
    expect(snap.trips).toHaveLength(expected.row_counts['trips']!);
    expect(snap.events.length).toBe(expected.row_counts['stop_events']);
    expect(snap.changeRules).toHaveLength(expected.row_counts['change_rules']!);
  });

  it('keeps null platform codes null (metro) and codes as strings', () => {
    expect(snap.platforms.map((p) => p.code)).toEqual(expected.platform_codes);
    expect(snap.platforms[1]!.mode).toBe('metro');
  });

  it('turns -1 sentinels into null', () => {
    expect(snap.complexes.map((c) => c.standardChangeS)).toEqual(
      expected.standard_change_s.map((v) => (v === -1 ? null : v)),
    );
    expect(snap.changeRules.map((r) => r.fromTripIdx)).toEqual(
      expected.change_rule_from_trip.map((v) => (v === -1 ? null : v)),
    );
    expect(snap.changeRules[0]!.transferType).toBe(3);
    expect(snap.changeRules[1]!.minTransferTimeS).toBe(180);
  });

  it('reads absolute UTC times exactly, including past midnight', () => {
    expect(Array.from(snap.events.arrival)).toEqual(expected.event_arrivals);
    expect(Array.from(snap.events.departure)).toEqual(expected.event_departures);
    const ic3567 = snap.trips.findIndex((t) => t.trainNumber === '3567');
    const lastEvent = snap.trips[ic3567]!.firstEvent + snap.trips[ic3567]!.eventCount - 1;
    expect(localIso(snap.events.arrival[lastEvent]!)).toBe(expected.ic3567_arrival_asd_local);
  });

  it('carries trip metadata and the manifest', () => {
    expect(snap.trips.map((t) => t.trainNumber)).toEqual(expected.train_numbers);
    expect(snap.trips[0]!.id).toBe('T_IC3567@20261211');
    expect(snap.id).toBe('contract-sample-v1');
    expect(snap.modes.cross_mode_change_s).toBe(300);
  });
});

describe('decodeSnapshot rejects what it cannot trust', () => {
  const routesFile = manifest.files.find((f) => f.table === 'routes')!.file;
  const withRoutes = (table: Table): Record<string, Uint8Array> => ({
    ...files,
    [routesFile]: tableToIPC(table, 'file'),
  });
  const str = (values: string[]) => vectorFromArray(values, new Utf8());

  it('a missing table', () => {
    const partial = Object.fromEntries(
      Object.entries(files).filter(([name]) => name !== routesFile),
    );
    expect(() => decodeSnapshot(manifest, partial)).toThrow(/missing table 'routes'/);
  });

  it('an unsupported format version', () => {
    const v2 = { ...manifest, format_version: 2 } as unknown as SnapshotManifest;
    expect(() => decodeSnapshot(v2, files)).toThrow(SnapshotFormatError);
  });

  it('a row count that differs from the manifest', () => {
    const lying: SnapshotManifest = {
      ...manifest,
      files: manifest.files.map((f) => (f.table === 'routes' ? { ...f, rows: f.rows + 1 } : f)),
    };
    expect(() => decodeSnapshot(lying, files)).toThrow(/manifest says/);
  });

  it('a wrong number of columns', () => {
    const t = new Table({ route_id: str(['R1', 'R2']) });
    expect(() => decodeSnapshot(manifest, withRoutes(t))).toThrow(/expected 5 columns/);
  });

  it('a renamed column', () => {
    const t = new Table({
      id: str(['R1', 'R2']),
      agency_id: str(['NS', 'GVB']),
      short_name: str(['IC', '52']),
      long_name: str(['Intercity', 'x']),
      mode: str(['rail', 'metro']),
    });
    expect(() => decodeSnapshot(manifest, withRoutes(t))).toThrow(/should be 'route_id'/);
  });

  it('a wrong column type', () => {
    const t = new Table({
      route_id: vectorFromArray([1, 2], new Int32()),
      agency_id: str(['NS', 'GVB']),
      short_name: str(['IC', '52']),
      long_name: str(['Intercity', 'x']),
      mode: str(['rail', 'metro']),
    });
    expect(() => decodeSnapshot(manifest, withRoutes(t))).toThrow(/route_id: expected utf8/);
  });

  it('a column whose nullability differs from the contract', () => {
    // Arrow JS marks fields nullable by default; route_id must not be nullable.
    const t = new Table({
      route_id: str(['R1', 'R2']),
      agency_id: str(['NS', 'GVB']),
      short_name: str(['IC', '52']),
      long_name: str(['Intercity', 'x']),
      mode: str(['rail', 'metro']),
    });
    expect(() => decodeSnapshot(manifest, withRoutes(t))).toThrow(/route_id: nullability/);
  });

  it('values outside the contract', () => {
    expect(asMode('metro', 'x')).toBe('metro');
    expect(() => asMode('hovercraft', 'platforms row 3')).toThrow(/unknown mode 'hovercraft'/);
    expect(asTransferType(3, 0)).toBe(3);
    expect(() => asTransferType(9, 4)).toThrow(/row 4: transfer_type 9/);
    expect(() => checkStopTypes(Uint8Array.of(0, 1, 2, 3), 'pickup')).not.toThrow();
    expect(() => checkStopTypes(Uint8Array.of(0, 3, 4), 'pickup')).toThrow(
      /stop_events row 2: pickup 4 is not 0-3/,
    );
    expect(() => checkStopTypes(Uint8Array.of(255), 'drop_off')).toThrow(
      /stop_events row 0: drop_off 255 is not 0-3/,
    );
  });

  it('stop events that belong to no trip', () => {
    const snap = decodeSnapshot(manifest, files);
    expect(() => checkEventCoverage(snap.trips, snap.events.length + 1)).toThrow(/cover/);
  });
});
