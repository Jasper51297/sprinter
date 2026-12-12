import { describe, expect, it } from 'vitest';
import type { ResolvedCase, ResolvedCaseSet } from '@sprinter/contracts';
import type { Engine, Itinerary, TransferDiagnosis, TransferEstimate } from '@sprinter/engine';
import { network } from '@sprinter/engine/testing';
import {
  containsTransfer,
  describeDiagnosis,
  exitCode,
  formatReport,
  queryAroundTransfer,
  runVerification,
} from './run.ts';

// a -> (IC 1) -> hub -> (IC 2) -> b ; the transfer under test is at 'hub'.
const net = network()
  .station('a', 'A', ['1'])
  .station('hub', 'Hub', ['5', '14'])
  .station('b', 'B', ['1'])
  .trip('IC 1', [
    ['a', '1', '07:59'],
    ['hub', '5', '08:03', '08:05'],
    ['b', '1', '08:30'],
  ])
  .trip('IC 2', [
    ['hub', '14', '08:05'],
    ['b', '1', '08:42'],
  ])
  .build();
const snap = net.snapshot;
const IC1 = snap.trips[0]!.id;
const IC2 = snap.trips[1]!.id;

function resolved(
  kind: 'golden' | 'negative',
  overrides: Partial<ResolvedCase> = {},
): ResolvedCase {
  return {
    id: `${kind}-case`,
    kind,
    source_file: `${kind}/${kind}-case.yaml`,
    fixture: 'fx',
    service_date: '20261211',
    query:
      kind === 'golden'
        ? {
            from_complex_id: 'stoparea:a',
            to_complex_id: 'stoparea:b',
            depart_after: net.time('07:59'),
            profile: 'running',
          }
        : null,
    transfer: {
      complex_id: 'stoparea:hub',
      arrive: { trip_id: IC1, train_number: '1', platform_id: 'hub-5', time: net.time('08:03') },
      depart: { trip_id: IC2, train_number: '2', platform_id: 'hub-14', time: net.time('08:05') },
    },
    profiles: kind === 'golden' ? ['running'] : ['relaxed', 'sprint'],
    observed: null,
    ...overrides,
  };
}

const transferItinerary = {
  legs: [{ kind: 'transfer', inboundTripIdx: 0, onwardTripIdx: 1 }],
  arrival: 0,
  transfers: 1,
} as unknown as Itinerary;

function fakeEngine(diagnosis: TransferDiagnosis, offers: readonly Itinerary[] = []): Engine {
  return {
    search: () => ({
      baseline: [],
      aggressive: offers,
      diagnostics: { runs: 1, rounds: 1, labels: 1 },
    }),
    fallbackFrom: () => null,
    explainTransfer: () => diagnosis,
  };
}

function run(
  cases: ResolvedCase[],
  engine: Engine,
  implemented = true,
  errors: ResolvedCaseSet['errors'] = [],
) {
  return runVerification({
    cases: { format_version: 1, cases, errors },
    snapshots: new Map([['fx', snap]]),
    engineFor: () => engine,
    engineImplemented: implemented,
  });
}

const estimate = {
  seconds: 131.4,
  breakdown: {
    alight: 8,
    onPlatform: 6,
    horizontal: 60,
    vertical: 23,
    gates: 0,
    doorLead: 20,
    reserve: 3,
    calibration: 11.4,
  },
} as unknown as TransferEstimate;

describe('golden cases', () => {
  it('PASS when the engine finds the transfer', () => {
    const r = run(
      [resolved('golden')],
      fakeEngine({ kind: 'found', itinerary: transferItinerary }),
    );
    expect(r.results[0]).toMatchObject({ status: 'PASS' });
  });

  it('PENDING (not PASS, not FAIL) while the engine is a stub', () => {
    const r = run([resolved('golden')], fakeEngine({ kind: 'not-implemented' }), false);
    expect(r.results[0]).toMatchObject({ status: 'PENDING' });
    expect(exitCode(r, false)).toBe(1);
    expect(exitCode(r, true)).toBe(0);
  });

  it('FAIL with the time breakdown when judged infeasible', () => {
    const r = run(
      [resolved('golden')],
      fakeEngine({ kind: 'infeasible', availableS: 120, needed: estimate }),
    );
    expect(r.results[0]!.status).toBe('FAIL');
    expect(r.results[0]!.detail).toContain('needs 131 s, has 120 s');
    expect(r.results[0]!.detail).toContain('gates 0, door lead 20');
    expect(exitCode(r, true)).toBe(1);
  });

  it('ERROR when the golden case has no query or its fixture is missing', () => {
    const noQuery = run(
      [resolved('golden', { query: null })],
      fakeEngine({ kind: 'not-implemented' }),
    );
    expect(noQuery.results[0]!.status).toBe('ERROR');
    const missing = run(
      [resolved('golden', { fixture: 'nope' })],
      fakeEngine({ kind: 'not-implemented' }),
    );
    expect(missing.results[0]!.detail).toContain("fixture 'nope'");
  });
});

describe('negative cases', () => {
  it('PENDING while the engine is a stub: offering nothing proves nothing', () => {
    const r = run([resolved('negative')], fakeEngine({ kind: 'not-implemented' }), false);
    expect(r.results[0]).toMatchObject({ status: 'PENDING' });
  });

  it('PASS when a real engine never offers it', () => {
    const r = run(
      [resolved('negative')],
      fakeEngine({ kind: 'infeasible', availableS: 60, needed: estimate }),
    );
    expect(r.results[0]).toMatchObject({ status: 'PASS' });
  });

  it('FAIL when search offers it, naming the profiles', () => {
    const r = run(
      [resolved('negative')],
      fakeEngine({ kind: 'no-path', detail: 'x' }, [transferItinerary]),
    );
    expect(r.results[0]).toMatchObject({
      status: 'FAIL',
      detail: 'offered under profile(s): relaxed, sprint',
    });
  });

  it('FAIL when explain says found even if search disagrees', () => {
    const r = run(
      [resolved('negative')],
      fakeEngine({ kind: 'found', itinerary: transferItinerary }),
    );
    expect(r.results[0]!.status).toBe('FAIL');
  });
});

describe('helpers', () => {
  it('turn resolver errors into ERROR results', () => {
    const r = run([], fakeEngine({ kind: 'not-implemented' }), true, [
      { source_file: 'negative/x.yaml', message: 'station not found' },
    ]);
    expect(r.results[0]).toMatchObject({ status: 'ERROR', kind: 'negative' });
  });

  it('build a query from the stop before the transfer to the stop after it', () => {
    const q = queryAroundTransfer(snap, resolved('negative'), {} as never, 1);
    expect(q).toMatchObject({
      from: 'stoparea:a',
      to: 'stoparea:b',
      departAfter: net.time('07:59'),
    });
    const bad = queryAroundTransfer(
      snap,
      resolved('negative', {
        transfer: {
          ...resolved('negative').transfer,
          arrive: { ...resolved('negative').transfer.arrive, trip_id: 'x' },
        },
      }),
      {} as never,
      1,
    );
    expect(bad).toBe('transfer trips are not in the snapshot');
    const notIntermediate = queryAroundTransfer(
      snap,
      resolved('negative', {
        transfer: { ...resolved('negative').transfer, complex_id: 'stoparea:b' },
      }),
      {} as never,
      1,
    );
    expect(notIntermediate).toContain('not an intermediate stop');
  });

  it('reports ERROR for a negative case whose transfer cannot be framed', () => {
    const c = resolved('negative', {
      transfer: { ...resolved('negative').transfer, complex_id: 'stoparea:b' },
    });
    expect(run([c], fakeEngine({ kind: 'no-path', detail: '' })).results[0]!.status).toBe('ERROR');
  });

  it('detect a transfer leg in itineraries', () => {
    const expected = { complexId: 'stoparea:hub', arriveTripId: IC1, departTripId: IC2 };
    expect(containsTransfer(snap, [transferItinerary], expected)).toBe(true);
    expect(containsTransfer(snap, [], expected)).toBe(false);
  });

  it('describe every diagnosis kind', () => {
    const kinds: TransferDiagnosis[] = [
      { kind: 'found', itinerary: transferItinerary },
      { kind: 'trip-not-in-snapshot', tripId: 't' },
      { kind: 'outside-window', detail: 'd' },
      { kind: 'max-transfers', needed: 5 },
      { kind: 'no-path', detail: 'd' },
      { kind: 'dominated-by', itinerary: transferItinerary },
      { kind: 'saves-no-time', itinerary: { ...transferItinerary, departure: -60 } },
      {
        kind: 'below-confidence-floor',
        itinerary: { ...transferItinerary, departure: -60 },
        pMake: 0.75,
        floor: 0.8,
      },
    ];
    expect(kinds.map(describeDiagnosis)).toEqual([
      'found',
      'trip t is not in the snapshot',
      'outside the search window: d',
      'needs 5 transfers, above the limit',
      'no legal walking path: d',
      'dominated by an itinerary arriving 0 with 1 transfers',
      'saves no time: an official itinerary leaving -60 arrives 0 with 1 transfers, so the bet is not shown',
      "below the confidence floor: the bet leaving -60 and arriving 0 has a 0.75 chance of making it, under the profile's floor of 0.8, so it is not shown",
    ]);
  });

  it('format a terse summary that flags the stub', () => {
    const r = run(
      [resolved('golden'), resolved('negative')],
      fakeEngine({ kind: 'not-implemented' }),
      false,
    );
    const text = formatReport(r, 'skipped');
    expect(text).toContain('golden   1 cases: 0 pass, 0 fail, 1 pending, 0 error');
    expect(text).toContain('negative 1 cases: 0 pass, 0 fail, 1 pending, 0 error');
    expect(text).toContain('engine   STUB');
  });
});
