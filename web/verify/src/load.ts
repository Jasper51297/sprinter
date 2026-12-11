/**
 * Loading the engine's inputs from disk: snapshots (SHA-256 checked before decoding), station
 * artefacts (data/stations/*.json) and the delay model (data/models/delay-model.json).
 *
 * Station artefacts and the delay model are optional: a missing directory or file means
 * heuristic geometry and unknown risk, never an error. A file that is present but malformed
 * is an error, so a broken build is not silently ignored.
 */
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readdir, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { DelayModel, SnapshotManifest, StationArtefact } from '@sprinter/contracts';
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

export class InputFormatError extends Error {
  override name = 'InputFormatError';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Shallow shape check of a station artefact. The Python builder validates the full contract
 * when writing; this guards against a wrong or truncated file being used as geometry.
 */
export function checkStationArtefact(value: unknown, source: string): StationArtefact {
  if (
    !isRecord(value) ||
    value['format_version'] !== 1 ||
    typeof value['complex_id'] !== 'string' ||
    typeof value['on_platform_default_m'] !== 'number' ||
    !Array.isArray(value['platforms']) ||
    !Array.isArray(value['pairs']) ||
    !value['pairs'].every(
      (p) =>
        isRecord(p) &&
        typeof p['from_platform_id'] === 'string' &&
        typeof p['to_platform_id'] === 'string' &&
        Array.isArray(p['paths']) &&
        p['paths'].length > 0,
    )
  ) {
    throw new InputFormatError(`${source}: not a station artefact (format_version 1)`);
  }
  return value as unknown as StationArtefact;
}

/** Shallow shape check of a delay model (see checkStationArtefact). */
export function checkDelayModel(value: unknown, source: string): DelayModel {
  const edges = isRecord(value) ? value['bin_edges_s'] : undefined;
  if (
    !isRecord(value) ||
    value['format_version'] !== 1 ||
    !Array.isArray(edges) ||
    edges.length < 2 ||
    !Array.isArray(value['entries']) ||
    !value['entries'].every(
      (e) =>
        isRecord(e) &&
        Array.isArray(e['arrival_delay_counts']) &&
        e['arrival_delay_counts'].length === edges.length - 1,
    )
  ) {
    throw new InputFormatError(`${source}: not a delay model (format_version 1)`);
  }
  return value as unknown as DelayModel;
}

/** Station artefacts by complex id; an absent directory gives an empty map. */
export async function loadStationArtefacts(dir: string): Promise<Map<string, StationArtefact>> {
  const stations = new Map<string, StationArtefact>();
  if (!existsSync(dir)) {
    return stations;
  }
  const files = (await readdir(dir)).filter((f) => f.endsWith('.json')).sort();
  for (const file of files) {
    const artefact = checkStationArtefact(
      JSON.parse(await readFile(join(dir, file), 'utf8')) as unknown,
      file,
    );
    stations.set(artefact.complex_id, artefact);
  }
  return stations;
}

/** The delay model, or undefined when the file does not exist. */
export async function loadDelayModel(file: string): Promise<DelayModel | undefined> {
  if (!existsSync(file)) {
    return undefined;
  }
  return checkDelayModel(JSON.parse(await readFile(file, 'utf8')) as unknown, file);
}
