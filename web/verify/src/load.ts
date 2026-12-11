/** Load a snapshot directory from disk, verifying every file's SHA-256 before decoding. */
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { SnapshotManifest } from '@sprinter/contracts';
import { decodeSnapshot, type TimetableSnapshot } from '@sprinter/engine';

export class SnapshotIntegrityError extends Error {
  override name = 'SnapshotIntegrityError';
}

export async function loadSnapshotDir(dir: string): Promise<TimetableSnapshot> {
  const manifest = JSON.parse(
    await readFile(join(dir, 'manifest.json'), 'utf8'),
  ) as SnapshotManifest;
  const files: Record<string, Uint8Array> = {};
  for (const entry of manifest.files) {
    const bytes = new Uint8Array(await readFile(join(dir, entry.file)));
    const digest = createHash('sha256').update(bytes).digest('hex');
    if (digest !== entry.sha256) {
      throw new SnapshotIntegrityError(`${entry.file}: sha256 does not match the manifest`);
    }
    files[entry.file] = bytes;
  }
  return decodeSnapshot(manifest, files);
}
