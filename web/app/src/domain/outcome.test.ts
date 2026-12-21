import type { RideLeg, SearchLookup, TransferLeg } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { BEST_BET, SAMPLE, SAMPLE_NOW } from '../test/fixtures.ts';
import type { LiveObservation } from './live.ts';
import {
  acceptedRecord,
  buildOutcomeExport,
  buildOutcomeRecord,
  displayText,
  legacyDisplay,
  parseSpare,
} from './outcome.ts';

/** The sample's best bet: the change at Rotterdam Centraal from 6 to 14. */
const LEG = SAMPLE.result.aggressive[BEST_BET]!.legs[1] as TransferLeg;

/** The ride that arrives at that change. */
const ARRIVAL = (SAMPLE.result.aggressive[BEST_BET]!.legs[0] as RideLeg).arrival;

function build(lookup: SearchLookup = SAMPLE.lookup) {
  return buildOutcomeRecord({
    id: '0b6f3c1e-1f7e-4d1c-9a63-2f9f3a7d5c11',
    at: SAMPLE_NOW,
    leg: LEG,
    lookup,
    profileId: 'running',
    outcome: 'just',
    inboundArrival: ARRIVAL,
  });
}

describe('buildOutcomeRecord', () => {
  it('fills the OutcomeRecord contract from a transfer of a server search', () => {
    const stored = build();
    expect(stored?.record).toEqual({
      id: '0b6f3c1e-1f7e-4d1c-9a63-2f9f3a7d5c11',
      at: SAMPLE_NOW,
      transfer: {
        complex_id: 'stoparea:17894',
        from_platform_id: '2993768',
        to_platform_id: '2993758',
        inbound_trip_id: '399185453@20261214',
        onward_trip_id: '404002614@20261214',
        service_date: '20261214',
        inbound_arrival: ARRIVAL,
      },
      profile_id: 'running',
      predicted: {
        needed_s: LEG.needed.seconds,
        available_s: 120,
        breakdown: {
          alight: 8,
          on_platform: 6.25,
          horizontal: LEG.needed.breakdown.horizontal,
          vertical: LEG.needed.breakdown.vertical,
          gates: 0,
          door_lead: 0,
          reserve: 3,
          calibration: 0,
        },
        // Your own estimate with your profile as set (here the same as the prediction).
        personal: {
          movement_s: 6.25 + LEG.needed.breakdown.horizontal + LEG.needed.breakdown.vertical,
          fixed_s: 8,
        },
      },
      outcome: 'just',
      spare_s: null,
      live: null,
    });
    expect(stored?.display).toEqual({
      station: 'Rotterdam Centraal',
      fromPlatform: 'platform 6',
      toPlatform: 'platform 14',
      inbound: 'S51 5019',
      onward: 'Intercity 28531',
    });
    // What the app builds is what the server accepts.
    expect(acceptedRecord(stored?.record)).toEqual(stored?.record);
  });

  it('records your own estimate when the prediction shown was the official change time', () => {
    const official = SAMPLE.result.baseline[1]!.legs[1] as TransferLeg;
    expect(official.needed.breakdown.reserve).toBe(official.needed.seconds); // NS's time
    const own = official.personalNeeded!.breakdown;
    const stored = buildOutcomeRecord({
      id: 'official-1',
      at: SAMPLE_NOW,
      leg: official,
      lookup: SAMPLE.lookup,
      profileId: 'running',
      outcome: 'room',
    });
    expect(stored?.record.predicted.needed_s).toBe(300); // NS's time at Rotterdam Centraal
    expect(stored?.record.predicted.personal).toEqual({
      movement_s: own.onPlatform + own.horizontal + own.vertical,
      fixed_s: own.alight + own.gates,
    });
    // Without a personal estimate (no path for your profile) there is none to record.
    const none = buildOutcomeRecord({
      id: 'official-2',
      at: SAMPLE_NOW,
      leg: { ...official, personalNeeded: null },
      lookup: SAMPLE.lookup,
      profileId: 'running',
      outcome: 'room',
    });
    expect(none?.record.predicted.personal).toBeNull();
    expect(acceptedRecord(stored?.record)).not.toBeNull();
  });

  it('keeps display names within the server limit (60 characters, no control characters)', () => {
    const long = 'Station with a very long name that goes on and on\nand on and on and on';
    const lookup: SearchLookup = {
      ...SAMPLE.lookup,
      complexes: {
        ...SAMPLE.lookup.complexes,
        [LEG.complexIdx]: { id: 'stoparea:17894', name: long, iffCode: 'rtd' },
      },
    };
    const station = build(lookup)!.display!.station;
    expect([...station]).toHaveLength(60);
    expect(station).not.toMatch(/\n/);
    expect(displayText('')).toBe('?');
    expect(displayText('\u0007')).toBe('?');
  });

  it('returns null when the lookup does not name the transfer', () => {
    expect(build({ complexes: {}, platforms: {}, trips: {} })).toBeNull();
  });
});

describe('parseSpare', () => {
  it('accepts empty or whole seconds up to 600', () => {
    expect(parseSpare('')).toEqual({ ok: true, value: null });
    expect(parseSpare(' 12 ')).toEqual({ ok: true, value: 12 });
    expect(parseSpare('-30')).toEqual({ ok: true, value: -30 });
    expect(parseSpare('601')).toEqual({ ok: false });
    expect(parseSpare('1.5')).toEqual({ ok: false });
  });
});

describe("acceptedRecord: the server's OutcomeRecord rules", () => {
  const record = build()!.record;
  const variant = (patch: (r: Record<string, unknown>) => void): unknown => {
    const copy = JSON.parse(JSON.stringify(record)) as Record<string, unknown>;
    patch(copy);
    return copy;
  };
  const transfer = (r: Record<string, unknown>) => r['transfer'] as Record<string, unknown>;

  it('accepts a record the app built and one with seconds to spare', () => {
    expect(acceptedRecord(record)).not.toBeNull();
    expect(acceptedRecord(variant((r) => (r['spare_s'] = -600)))).not.toBeNull();
    expect(acceptedRecord(variant((r) => delete r['spare_s']))).not.toBeNull();
    // Records from before the inbound arrival was recorded.
    expect(acceptedRecord(variant((r) => delete transfer(r)['inbound_arrival']))).not.toBeNull();
    expect(acceptedRecord(variant((r) => (transfer(r)['inbound_arrival'] = null)))).not.toBeNull();
    expect(
      acceptedRecord(
        variant((r) => delete (r['predicted'] as Record<string, unknown>)['personal']),
      ),
    ).not.toBeNull();
  });

  it.each([
    ['an id with a space', (r: Record<string, unknown>) => (r['id'] = 'a b')],
    ['an id of 65 characters', (r: Record<string, unknown>) => (r['id'] = 'a'.repeat(65))],
    [
      'a trip id with a space (demo data)',
      (r: Record<string, unknown>) => {
        transfer(r)['inbound_trip_id'] = 'IC 2811@20261211';
      },
    ],
    [
      'a service date with dashes',
      (r: Record<string, unknown>) => {
        transfer(r)['service_date'] = '2026-12-14';
      },
    ],
    [
      'an unknown breakdown term',
      (r: Record<string, unknown>) => {
        (r['predicted'] as Record<string, Record<string, number>>)['breakdown']!['crowding'] = 3;
      },
    ],
    [
      'a negative time needed',
      (r: Record<string, unknown>) => {
        (r['predicted'] as Record<string, number>)['needed_s'] = -1;
      },
    ],
    ['an unknown outcome', (r: Record<string, unknown>) => (r['outcome'] = 'maybe')],
    ['an unknown profile', (r: Record<string, unknown>) => (r['profile_id'] = 'jog')],
    ['spare seconds beyond 600', (r: Record<string, unknown>) => (r['spare_s'] = 601)],
    ['a fractional time', (r: Record<string, unknown>) => (r['at'] = 1.5)],
    [
      'a time beyond one day',
      (r: Record<string, unknown>) => {
        (r['predicted'] as Record<string, number>)['available_s'] = 1e300;
      },
    ],
    [
      'a negative movement in your estimate',
      (r: Record<string, unknown>) => {
        (r['predicted'] as Record<string, unknown>)['personal'] = { movement_s: -1, fixed_s: 8 };
      },
    ],
    [
      'an unknown field in your estimate',
      (r: Record<string, unknown>) => {
        (r['predicted'] as Record<string, unknown>)['personal'] = {
          movement_s: 40,
          fixed_s: 8,
          pace: 3,
        };
      },
    ],
    [
      'a live movement as text',
      (r: Record<string, unknown>) => {
        r['live'] = {
          platform_code: null,
          platform_changed: false,
          available_s: null,
          needed_s: null,
          movement_s: '40',
        };
      },
    ],
    [
      'an inbound arrival as text',
      (r: Record<string, unknown>) => {
        transfer(r)['inbound_arrival'] = '08:03';
      },
    ],
    ['an unknown field', (r: Record<string, unknown>) => (r['extra'] = 1)],
  ])('refuses %s', (_, patch) => {
    expect(acceptedRecord(variant(patch))).toBeNull();
  });

  it('refuses what is not a record at all', () => {
    expect(acceptedRecord(null)).toBeNull();
    expect(acceptedRecord([record])).toBeNull();
  });
});

describe('buildOutcomeExport', () => {
  it('writes the OutcomeExport format', () => {
    const record = build()!.record;
    expect(buildOutcomeExport([record], SAMPLE_NOW, '0.1.0')).toEqual({
      format_version: 1,
      exported_at: SAMPLE_NOW,
      app_version: '0.1.0',
      records: [record],
    });
  });
});

describe('live context (OutcomeRecord.live)', () => {
  const CONTEXT = { platform_code: '12', platform_changed: true, available_s: 95, needed_s: 68.4 };
  const LIVE = { ...CONTEXT, age_s: 75 };

  function logged(live: LiveObservation | null, at: number = SAMPLE_NOW) {
    return buildOutcomeRecord({
      id: 'live-1',
      at,
      leg: LEG,
      lookup: SAMPLE.lookup,
      profileId: 'running',
      outcome: 'missed',
      live,
    });
  }

  it('is recorded when the outcome is logged in live mode, and accepted by the server rules', () => {
    const stored = logged({ context: CONTEXT, fetchedAt: SAMPLE_NOW - 75 });
    expect(stored?.record.live).toEqual(LIVE);
    // The transfer and prediction stay those of the search.
    expect(stored?.record.transfer.to_platform_id).toBe('2993758');
    expect(stored?.record.predicted.available_s).toBe(120);
    expect(acceptedRecord(stored?.record)).not.toBeNull();
  });

  it("records the data's age at the moment the outcome is logged", () => {
    const observed = { context: CONTEXT, fetchedAt: SAMPLE_NOW - 10 };
    // Logged 50 s after the screen last showed it: data behind a STALE verdict.
    expect(logged(observed, SAMPLE_NOW + 50)?.record.live?.age_s).toBe(60);
    // A phone clock behind the server's: the data counts as fresh, never as negative age.
    expect(logged(observed, SAMPLE_NOW - 30)?.record.live?.age_s).toBe(0);
    // No live data: no age.
    expect(logged({ context: CONTEXT, fetchedAt: null })?.record.live?.age_s).toBeNull();
    // Logged from a search, not in live mode: no live context at all.
    expect(logged(null)?.record.live).toBeNull();
  });

  it.each([
    ['a platform code starting with a space', { ...LIVE, platform_code: ' 12' }],
    ['a platform code ending with a space', { ...LIVE, platform_code: '12 ' }],
    ['a negative time needed', { ...LIVE, needed_s: -1 }],
    ['a missing field', { platform_code: '12', platform_changed: true, available_s: 95 }],
    ['an unknown field', { ...LIVE, extra: 1 }],
    ['a changed flag that is not a boolean', { ...LIVE, platform_changed: 1 }],
    ['a negative age', { ...LIVE, age_s: -1 }],
    ['an age that is not whole seconds', { ...LIVE, age_s: 7.5 }],
    ['an age given as text', { ...LIVE, age_s: '75' }],
    ['an age beyond 2^32 - 1', { ...LIVE, age_s: 2 ** 32 }],
  ])('is refused with %s', (_, live) => {
    expect(acceptedRecord({ ...build()!.record, live })).toBeNull();
  });

  it('may be absent or null (logged from a search, or by an earlier version)', () => {
    const record: Record<string, unknown> = { ...build()!.record };
    delete record['live'];
    expect(acceptedRecord(record)).not.toBeNull();
    expect(acceptedRecord({ ...record, live: null })).not.toBeNull();
  });

  it('may have no age, or a null one', () => {
    expect(acceptedRecord({ ...build()!.record, live: CONTEXT })).not.toBeNull();
    expect(
      acceptedRecord({ ...build()!.record, live: { ...CONTEXT, age_s: null } }),
    ).not.toBeNull();
  });

  it('keeps its age in the export', () => {
    const record = logged({ context: CONTEXT, fetchedAt: SAMPLE_NOW - 75 })!.record;
    expect(buildOutcomeExport([record], SAMPLE_NOW, '0.1.0').records[0]?.live).toEqual(LIVE);
  });
});

describe('legacyDisplay', () => {
  it('cleans names an earlier version stored; anything else is null', () => {
    const names = {
      station: 'Rotterdam\nCentraal',
      fromPlatform: 'platform 6',
      toPlatform: 'platform 14',
      inbound: 'x'.repeat(70),
      onward: 'IC 1',
    };
    expect(legacyDisplay(names)).toEqual({
      ...names,
      station: 'Rotterdam Centraal',
      inbound: 'x'.repeat(60),
    });
    expect(legacyDisplay(null)).toBeNull();
    expect(legacyDisplay({ ...names, onward: 4 })).toBeNull();
  });
});
