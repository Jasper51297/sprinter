/**
 * Run resolved golden and negative cases against an engine and classify every result.
 *
 * Statuses:
 * - PASS     golden found / negative not offered by a real engine
 * - FAIL     golden not found (with the engine's diagnosis) / negative offered
 * - PENDING  the engine is not implemented yet; nothing can be concluded
 * - ERROR    the case could not be validated or resolved (bad YAML, unknown train, ...)
 */
import type { ResolvedCase, ResolvedCaseSet } from '@sprinter/contracts';
import {
  DEFAULT_PROFILES,
  type Engine,
  type ExpectedTransfer,
  type Itinerary,
  type Query,
  type TimetableSnapshot,
  type TransferDiagnosis,
} from '@sprinter/engine';

export type Status = 'PASS' | 'FAIL' | 'PENDING' | 'ERROR';

export interface CaseResult {
  readonly id: string;
  readonly kind: 'golden' | 'negative';
  readonly sourceFile: string;
  readonly status: Status;
  readonly detail: string;
}

export interface VerifyReport {
  readonly results: readonly CaseResult[];
  readonly engineImplemented: boolean;
}

export interface RunOptions {
  readonly cases: ResolvedCaseSet;
  readonly snapshots: ReadonlyMap<string, TimetableSnapshot>;
  readonly engineFor: (snapshot: TimetableSnapshot) => Engine;
  readonly engineImplemented: boolean;
  /** Search window and transfer limit used for golden queries. */
  readonly windowS?: number;
  readonly maxTransfers?: number;
}

const DEFAULT_WINDOW_S = 3600;
const DEFAULT_MAX_TRANSFERS = 4;

function expectedOf(c: ResolvedCase): ExpectedTransfer {
  return {
    complexId: c.transfer.complex_id,
    arriveTripId: c.transfer.arrive.trip_id,
    departTripId: c.transfer.depart.trip_id,
  };
}

/** True if any itinerary changes from the expected inbound to the expected onward trip. */
export function containsTransfer(
  snapshot: TimetableSnapshot,
  itineraries: readonly Itinerary[],
  expected: ExpectedTransfer,
): boolean {
  return itineraries.some((it) =>
    it.legs.some(
      (leg) =>
        leg.kind === 'transfer' &&
        snapshot.trips[leg.inboundTripIdx]?.id === expected.arriveTripId &&
        snapshot.trips[leg.onwardTripIdx]?.id === expected.departTripId,
    ),
  );
}

export function describeDiagnosis(d: TransferDiagnosis): string {
  switch (d.kind) {
    case 'found':
      return 'found';
    case 'not-implemented':
      return 'engine not implemented yet';
    case 'trip-not-in-snapshot':
      return `trip ${d.tripId} is not in the snapshot`;
    case 'outside-window':
      return `outside the search window: ${d.detail}`;
    case 'max-transfers':
      return `needs ${d.needed} transfers, above the limit`;
    case 'no-path':
      return `no legal walking path: ${d.detail}`;
    case 'infeasible': {
      const b = d.needed.breakdown;
      return (
        `judged infeasible: needs ${Math.round(d.needed.seconds)} s, has ${d.availableS} s ` +
        `(alight ${b.alight}, platform ${b.onPlatform}, horizontal ${b.horizontal}, ` +
        `vertical ${b.vertical}, gates ${b.gates}, door lead ${b.doorLead}, reserve ${b.reserve}, ` +
        `calibration ${b.calibration})`
      );
    }
    case 'dominated-by':
      return `dominated by an itinerary arriving ${d.itinerary.arrival} with ${d.itinerary.transfers} transfers`;
    case 'saves-no-time':
      return (
        `saves no time: an official itinerary leaving ${d.itinerary.departure} arrives ` +
        `${d.itinerary.arrival} with ${d.itinerary.transfers} transfers, so the bet is not shown`
      );
    case 'below-confidence-floor':
      return (
        `below the confidence floor: the bet leaving ${d.itinerary.departure} and arriving ` +
        `${d.itinerary.arrival} has a ${d.pMake} chance of making it, under the profile's floor ` +
        `of ${d.floor}, so it is not shown`
      );
  }
}

/** Origin/destination around a transfer: the inbound train's previous stop to the onward's next. */
export function queryAroundTransfer(
  snapshot: TimetableSnapshot,
  c: ResolvedCase,
  profile: Query['profile'],
  maxTransfers: number,
): Query | string {
  const tripIdx = (id: string) => snapshot.trips.findIndex((t) => t.id === id);
  const inbound = tripIdx(c.transfer.arrive.trip_id);
  const onward = tripIdx(c.transfer.depart.trip_id);
  if (inbound === -1 || onward === -1) {
    return 'transfer trips are not in the snapshot';
  }
  const complexAt = (row: number) =>
    snapshot.platforms[snapshot.events.platformIdx[row] ?? -1]?.complexIdx ?? -1;
  const target = snapshot.complexes.findIndex((cx) => cx.id === c.transfer.complex_id);
  const inTrip = snapshot.trips[inbound];
  const onTrip = snapshot.trips[onward];
  if (inTrip === undefined || onTrip === undefined) {
    return 'transfer trips are not in the snapshot';
  }
  let arriveRow = -1;
  for (let r = inTrip.firstEvent + 1; r < inTrip.firstEvent + inTrip.eventCount; r++) {
    if (complexAt(r) === target) arriveRow = r;
  }
  let departRow = -1;
  for (let r = onTrip.firstEvent; r < onTrip.firstEvent + onTrip.eventCount - 1; r++) {
    if (complexAt(r) === target && departRow === -1) departRow = r;
  }
  const from = snapshot.complexes[complexAt(arriveRow - 1)];
  const to = snapshot.complexes[complexAt(departRow + 1)];
  const departAfter = snapshot.events.departure[arriveRow - 1];
  if (arriveRow === -1 || departRow === -1 || !from || !to || departAfter === undefined) {
    return 'transfer station is not an intermediate stop of both trains';
  }
  return { from: from.id, to: to.id, departAfter, windowS: 0, profile, maxTransfers };
}

function runGolden(c: ResolvedCase, snapshot: TimetableSnapshot, engine: Engine, opts: RunOptions) {
  const q = c.query;
  if (q === null) {
    return { status: 'ERROR' as const, detail: 'golden case without a query' };
  }
  const query: Query = {
    from: q.from_complex_id,
    to: q.to_complex_id,
    departAfter: q.depart_after,
    windowS: opts.windowS ?? DEFAULT_WINDOW_S,
    profile: DEFAULT_PROFILES[q.profile],
    maxTransfers: opts.maxTransfers ?? DEFAULT_MAX_TRANSFERS,
  };
  const diagnosis = engine.explainTransfer(query, expectedOf(c));
  if (diagnosis.kind === 'found') {
    return { status: 'PASS' as const, detail: 'found' };
  }
  if (diagnosis.kind === 'not-implemented') {
    return { status: 'PENDING' as const, detail: describeDiagnosis(diagnosis) };
  }
  return { status: 'FAIL' as const, detail: describeDiagnosis(diagnosis) };
}

function runNegative(
  c: ResolvedCase,
  snapshot: TimetableSnapshot,
  engine: Engine,
  opts: RunOptions,
) {
  if (!opts.engineImplemented) {
    return {
      status: 'PENDING' as const,
      detail: 'engine not implemented yet (a stub offers nothing)',
    };
  }
  const offeredUnder: string[] = [];
  for (const profileId of c.profiles) {
    const query = queryAroundTransfer(snapshot, c, DEFAULT_PROFILES[profileId], 1);
    if (typeof query === 'string') {
      return { status: 'ERROR' as const, detail: query };
    }
    const result = engine.search(query);
    const all = [...result.baseline, ...result.aggressive];
    const explained = engine.explainTransfer(query, expectedOf(c));
    if (containsTransfer(snapshot, all, expectedOf(c)) || explained.kind === 'found') {
      offeredUnder.push(profileId);
    }
  }
  return offeredUnder.length > 0
    ? { status: 'FAIL' as const, detail: `offered under profile(s): ${offeredUnder.join(', ')}` }
    : { status: 'PASS' as const, detail: `not offered under ${c.profiles.join(', ')}` };
}

export function runVerification(opts: RunOptions): VerifyReport {
  const results: CaseResult[] = opts.cases.errors.map((e) => ({
    id: e.source_file,
    kind: e.source_file.startsWith('negative/') ? 'negative' : 'golden',
    sourceFile: e.source_file,
    status: 'ERROR',
    detail: e.message,
  }));
  const engines = new Map<string, Engine>();
  for (const c of opts.cases.cases) {
    const snapshot = opts.snapshots.get(c.fixture);
    if (snapshot === undefined) {
      results.push({
        id: c.id,
        kind: c.kind,
        sourceFile: c.source_file,
        status: 'ERROR',
        detail: `snapshot for fixture '${c.fixture}' not loaded`,
      });
      continue;
    }
    let engine = engines.get(c.fixture);
    if (engine === undefined) {
      engine = opts.engineFor(snapshot);
      engines.set(c.fixture, engine);
    }
    const outcome =
      c.kind === 'golden'
        ? runGolden(c, snapshot, engine, opts)
        : runNegative(c, snapshot, engine, opts);
    results.push({ id: c.id, kind: c.kind, sourceFile: c.source_file, ...outcome });
  }
  return { results, engineImplemented: opts.engineImplemented };
}

export function exitCode(report: VerifyReport, allowPending: boolean): number {
  return report.results.some(
    (r) => r.status === 'FAIL' || r.status === 'ERROR' || (r.status === 'PENDING' && !allowPending),
  )
    ? 1
    : 0;
}

export function formatReport(report: VerifyReport, baselineNote: string): string {
  const lines: string[] = [];
  for (const kind of ['golden', 'negative'] as const) {
    const rs = report.results.filter((r) => r.kind === kind);
    const count = (s: Status) => rs.filter((r) => r.status === s).length;
    lines.push(
      `${kind.padEnd(8)} ${rs.length} cases: ${count('PASS')} pass, ${count('FAIL')} fail, ` +
        `${count('PENDING')} pending, ${count('ERROR')} error`,
    );
    for (const r of rs.filter((x) => x.status !== 'PASS')) {
      lines.push(`  ${r.status.padEnd(7)} ${r.sourceFile}: ${r.detail}`);
    }
  }
  if (baselineNote !== '') {
    lines.push(`baseline ${baselineNote}`);
  }
  if (!report.engineImplemented) {
    lines.push(
      'engine   STUB: no golden or negative case can pass until the engine lands (Phase 3)',
    );
  }
  return lines.join('\n');
}
