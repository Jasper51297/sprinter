import { cpSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { loadSnapshotDir, SnapshotIntegrityError } from './load.ts';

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
