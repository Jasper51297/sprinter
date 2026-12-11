import { cpSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  checkDelayModel,
  checkStationArtefact,
  InputFormatError,
  loadDelayModel,
  loadSnapshotDir,
  loadStationArtefacts,
  SnapshotIntegrityError,
} from './load.ts';

const SAMPLE = fileURLToPath(
  new URL('../../../data/fixtures/snapshots/contract-sample', import.meta.url),
);

describe('loadSnapshotDir', () => {
  it('loads a snapshot whose hashes match', async () => {
    const snap = await loadSnapshotDir(SAMPLE);
    expect(snap.id).toBe('contract-sample-v1');
    expect(snap.trips).toHaveLength(3);
  });

  it('refuses a file whose bytes do not match the manifest hash', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'sprinter-snap-'));
    cpSync(SAMPLE, dir, { recursive: true });
    const target = join(dir, 'routes.arrow');
    const bytes = readFileSync(target);
    const at = bytes.length - 20;
    bytes.writeUInt8(bytes.readUInt8(at) ^ 0xff, at);
    writeFileSync(target, bytes);
    await expect(loadSnapshotDir(dir)).rejects.toBeInstanceOf(SnapshotIntegrityError);
  });
});

describe('optional model inputs', () => {
  const artefact = {
    format_version: 1,
    complex_id: 'stoparea:rtd',
    name: 'Rotterdam Centraal',
    coverage: 'heuristic',
    builder_version: 't',
    on_platform_default_m: 20,
    platforms: [],
    pairs: [{ from_platform_id: 'a', to_platform_id: 'b', paths: [{}] }],
  };
  const delayModel = {
    format_version: 1,
    built_at: 0,
    source: 'test',
    months: [],
    bin_edges_s: [0, 60, 120],
    entries: [{ level: 'global', n: 2, arrival_delay_counts: [1, 1] }],
  };

  it('treats absent files as absent (heuristic geometry, unknown risk)', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'sprinter-in-'));
    expect((await loadStationArtefacts(join(dir, 'nope'))).size).toBe(0);
    expect(await loadDelayModel(join(dir, 'nope.json'))).toBeUndefined();
  });

  it('loads station artefacts by complex id and a delay model', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'sprinter-in-'));
    writeFileSync(join(dir, 'rtd.json'), JSON.stringify(artefact));
    writeFileSync(join(dir, 'notes.txt'), 'ignored');
    writeFileSync(join(dir, 'delay-model.json'), JSON.stringify(delayModel));
    mkdirSync(join(dir, 'stations'));
    writeFileSync(join(dir, 'stations', 'rtd.json'), JSON.stringify(artefact));
    const stations = await loadStationArtefacts(join(dir, 'stations'));
    expect([...stations.keys()]).toEqual(['stoparea:rtd']);
    expect((await loadDelayModel(join(dir, 'delay-model.json')))?.source).toBe('test');
  });

  it('refuses malformed files instead of ignoring them', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'sprinter-in-'));
    writeFileSync(join(dir, 'bad.json'), JSON.stringify({ ...artefact, format_version: 2 }));
    await expect(loadStationArtefacts(dir)).rejects.toBeInstanceOf(InputFormatError);
    expect(() => checkStationArtefact([], 'x')).toThrow(InputFormatError);
    expect(() =>
      checkStationArtefact({ ...artefact, pairs: [{ from_platform_id: 'a', paths: [] }] }, 'x'),
    ).toThrow(InputFormatError);
    const file = join(dir, 'model.json');
    writeFileSync(file, JSON.stringify({ ...delayModel, bin_edges_s: [0, 60] }));
    await expect(loadDelayModel(file)).rejects.toBeInstanceOf(InputFormatError);
    expect(() => checkDelayModel(null, 'x')).toThrow(InputFormatError);
    expect(() => checkDelayModel({ ...delayModel, bin_edges_s: [0] }, 'x')).toThrow(
      InputFormatError,
    );
  });
});
