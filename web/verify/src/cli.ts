/**
 * `make verify` entry point. Reads the resolved cases (written by the Python resolver), loads
 * the fixture snapshots, runs the engine and prints a terse summary.
 *
 *   node verify/src/cli.ts --cases FILE --snapshots DIR [--recordings DIR] [--allow-pending]
 *                          [--stations DIR] [--delay-model FILE]
 *
 * Station artefacts (default data/stations/*.json) and the delay model (default
 * data/models/delay-model.json) are optional: without them the engine uses heuristic station
 * geometry and reports risk as unknown.
 *
 * Exit code 1 on any FAIL or ERROR, and on PENDING unless --allow-pending (used by CI only
 * until the real engine lands).
 */
import { existsSync, readdirSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import type { ResolvedCaseSet } from '@sprinter/contracts';
import {
  createEngine,
  createRiskModel,
  createTransferModels,
  ENGINE_IMPLEMENTED,
  type TimetableSnapshot,
} from '@sprinter/engine';
import { loadDelayModel, loadSnapshotDir, loadStationArtefacts } from './load.ts';
import { exitCode, formatReport, runVerification } from './run.ts';

const { values } = parseArgs({
  options: {
    cases: { type: 'string' },
    snapshots: { type: 'string' },
    recordings: { type: 'string' },
    'allow-pending': { type: 'boolean', default: false },
    stations: {
      type: 'string',
      default: fileURLToPath(new URL('../../../data/stations', import.meta.url)),
    },
    'delay-model': {
      type: 'string',
      default: fileURLToPath(new URL('../../../data/models/delay-model.json', import.meta.url)),
    },
  },
});
if (values.cases === undefined || values.snapshots === undefined) {
  console.error('usage: cli.ts --cases FILE --snapshots DIR [--recordings DIR] [--allow-pending]');
  process.exit(2);
}

const cases = JSON.parse(await readFile(values.cases, 'utf8')) as ResolvedCaseSet;
const snapshots = new Map<string, TimetableSnapshot>();
for (const fixture of new Set(cases.cases.map((c) => c.fixture))) {
  snapshots.set(fixture, await loadSnapshotDir(join(values.snapshots, fixture)));
}

const recordings =
  values.recordings !== undefined && existsSync(values.recordings)
    ? readdirSync(values.recordings).filter((f) => f.endsWith('.json'))
    : [];
const baselineNote =
  recordings.length === 0
    ? 'skipped: no NS recordings yet (`make verify-record` arrives with the NS client, Phase 3)'
    : `${recordings.length} recordings found; comparison arrives with the engine (Phase 3)`;

const stations = await loadStationArtefacts(values.stations);
const delayModel = await loadDelayModel(values['delay-model']);

const report = runVerification({
  cases,
  snapshots,
  engineFor: (snapshot) =>
    createEngine(
      snapshot,
      createTransferModels(snapshot, stations),
      createRiskModel(snapshot, delayModel),
    ),
  engineImplemented: ENGINE_IMPLEMENTED,
});
console.log(formatReport(report, baselineNote));
console.log(
  `models   station geometry: ${stations.size === 0 ? 'heuristic only (no data/stations)' : `${stations.size} station artefacts`}; ` +
    `risk: ${delayModel === undefined ? 'unknown (no delay model)' : `delay model from ${delayModel.source}`}`,
);
process.exit(exitCode(report, values['allow-pending']));
