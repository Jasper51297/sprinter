/**
 * Engine benchmark on the real fixture snapshot (tt2027_20261214, built by `make verify` or
 * `make cases`). Skipped when the snapshot has not been built yet.
 *
 * Target (docs/engine.md): a typical query (one hour of departures, up to 4 transfers, both
 * passes, fallbacks and bets) under 300 ms in Node. The assertion is deliberately lenient
 * (machines differ); the measured numbers are printed. In the normal test run each query is
 * timed once (cheap under coverage); `make bench` times each query five times:
 *
 *   make bench     # = SPRINTER_BENCH_SAMPLES=5 vitest run verify/src/engine.bench.test.ts
 */
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  createEngine,
  createRiskModel,
  createTransferModels,
  DEFAULT_PROFILES,
  type Query,
} from '@sprinter/engine';
import { loadSnapshotDir } from './load.ts';

const SNAPSHOT = fileURLToPath(
  new URL('../../../data/runtime/snapshots/tt2027_20261214', import.meta.url),
);
const SAMPLES = Math.max(1, Number(process.env['SPRINTER_BENCH_SAMPLES'] ?? '1'));
/** 2026-12-14 (Monday) 08:00 Europe/Amsterdam = 07:00 UTC. */
const MONDAY_0800 = 1797231600;

/** Origin → destination by NS code: short and long, rail and rail+metro interchanges. */
const PAIRS: readonly (readonly [string, string])[] = [
  ['sdm', 'ut'],
  ['asd', 'ehv'],
  ['gvc', 'gn'],
  ['rtd', 'asd'],
  ['ut', 'mt'],
  ['amf', 'rtd'],
  ['ledn', 'nm'],
  ['hlm', 'zl'],
  ['shl', 'ah'],
  ['dt', 'lw'],
];

function percentile(sorted: readonly number[], p: number): number {
  return sorted[Math.min(sorted.length - 1, Math.floor(p * sorted.length))] as number;
}

describe.skipIf(!existsSync(SNAPSHOT))('engine benchmark (fixture tt2027_20261214)', () => {
  it('answers typical queries quickly', async () => {
    const snapshot = await loadSnapshotDir(SNAPSHOT);
    const engine = createEngine(
      snapshot,
      createTransferModels(snapshot),
      createRiskModel(snapshot),
    );
    const id = (code: string) => {
      const c = snapshot.complexes.find((x) => x.iffCode?.toLowerCase() === code);
      if (c === undefined) throw new Error(`no station ${code}`);
      return c.id;
    };
    const queries: Query[] = PAIRS.map(([from, to]) => ({
      from: id(from),
      to: id(to),
      departAfter: MONDAY_0800,
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 4,
    }));

    const t0 = performance.now();
    engine.search(queries[0] as Query); // builds the timetable index once
    const firstMs = performance.now() - t0;

    const rows: string[] = [];
    const times: number[] = [];
    for (const [i, query] of queries.entries()) {
      const samples: number[] = [];
      let result = engine.search(query);
      for (let r = 0; r < SAMPLES; r++) {
        const start = performance.now();
        result = engine.search(query);
        samples.push(performance.now() - start);
      }
      samples.sort((a, b) => a - b);
      const median = percentile(samples, 0.5);
      times.push(median);
      const [from, to] = PAIRS[i] as readonly [string, string];
      rows.push(
        `${from.padEnd(4)} → ${to.padEnd(4)} ${median.toFixed(1).padStart(6)} ms  ` +
          `${result.baseline.length} baseline, ${result.aggressive.length} aggressive, ` +
          `${result.diagnostics.runs} runs, ${result.diagnostics.labels} labels`,
      );
    }
    times.sort((a, b) => a - b);
    const mean = times.reduce((a, b) => a + b, 0) / times.length;
    console.log(
      [
        `first query (incl. index build): ${firstMs.toFixed(0)} ms`,
        ...rows,
        `median ${percentile(times, 0.5).toFixed(1)} ms, mean ${mean.toFixed(1)} ms, ` +
          `max ${(times.at(-1) as number).toFixed(1)} ms over ${times.length} queries ` +
          `(median of ${SAMPLES} run(s) each)`,
      ].join('\n'),
    );
    // Lenient: the 300 ms target is reported above, not enforced on every machine.
    expect(times.at(-1) as number).toBeLessThan(3000);
  }, 120_000);
});
