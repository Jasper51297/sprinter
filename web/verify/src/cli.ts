/**
 * `make verify` entry point. Reads the resolved cases (written by the Python resolver), loads
 * the fixture snapshots, runs the engine and prints a terse summary.
 *
 *   node verify/src/cli.ts --cases FILE --snapshots DIR [--recordings DIR] [--allow-pending]
 *
 * Exit code 1 on any FAIL or ERROR, and on PENDING unless --allow-pending (used by CI only
 * until the real engine lands).
 */
import { existsSync, readdirSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import type { ResolvedCaseSet } from '@sprinter/contracts';
import {
  createEngine,
  ENGINE_IMPLEMENTED,
  stubRiskModel,
  stubTransferModels,
  type TimetableSnapshot,
} from '@sprinter/engine';
import { loadSnapshotDir } from './load.ts';
import { exitCode, formatReport, runVerification } from './run.ts';

const { values } = parseArgs({
  options: {
    cases: { type: 'string' },
    snapshots: { type: 'string' },
    recordings: { type: 'string' },
    'allow-pending': { type: 'boolean', default: false },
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

const report = runVerification({
  cases,
  snapshots,
  engineFor: (snapshot) => createEngine(snapshot, stubTransferModels, stubRiskModel),
  engineImplemented: ENGINE_IMPLEMENTED,
});
console.log(formatReport(report, baselineNote));
process.exit(exitCode(report, values['allow-pending']));
