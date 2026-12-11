import type { TransferLeg } from '@sprinter/engine';
import { describe, expect, it } from 'vitest';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { T0 } from '../test/fixtures.ts';
import {
  buildOutcomeExport,
  buildOutcomeRecord,
  parseOutcomeExport,
  parseSpare,
} from './outcome.ts';

async function aTransfer() {
  const engine = createFakeEngine(T0);
  const view = await engine.search({
    from: 'stoparea:sdm',
    to: 'stoparea:asd',
    departAfter: T0,
    windowS: 3600,
    profile: DEFAULT_PROFILES.brisk,
    maxTransfers: 3,
  });
  const leg = view.result.aggressive[0]!.legs[1] as TransferLeg;
  return { leg, lookup: view.lookup };
}

describe('buildOutcomeRecord', () => {
  it('fills the OutcomeRecord contract from a transfer', async () => {
    const { leg, lookup } = await aTransfer();
    const stored = buildOutcomeRecord({
      id: 'id-1',
      at: T0,
      leg,
      lookup,
      profileId: 'brisk',
      outcome: 'just',
    });
    expect(stored?.record).toEqual({
      id: 'id-1',
      at: T0,
      transfer: {
        complex_id: 'stoparea:ut',
        from_platform_id: 'ut-18',
        to_platform_id: 'ut-19',
        inbound_trip_id: 'IC 2811@20261211',
        onward_trip_id: 'IC 3511@20261211',
        service_date: '20261211',
      },
      profile_id: 'brisk',
      predicted: {
        needed_s: leg.needed.seconds,
        available_s: 120,
        breakdown: {
          alight: 12,
          on_platform: 11.1,
          horizontal: 6.7,
          vertical: 0,
          gates: 0,
          door_lead: leg.needed.breakdown.doorLead,
          reserve: 5,
          calibration: 0,
        },
      },
      outcome: 'just',
      spare_s: null,
    });
    expect(stored?.display).toEqual({
      station: 'Utrecht Centraal',
      fromPlatform: 'platform 18',
      toPlatform: 'platform 19',
      inbound: 'IC 2811',
      onward: 'IC 3511',
    });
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

describe('export / import', () => {
  it('round-trips through JSON', async () => {
    const { leg, lookup } = await aTransfer();
    const stored = buildOutcomeRecord({
      id: 'x',
      at: T0,
      leg,
      lookup,
      profileId: 'sprint',
      outcome: 'room',
    })!;
    const exported = buildOutcomeExport([{ ...stored.record, spare_s: 8 }], T0, '0.1.0');
    const parsed = parseOutcomeExport(JSON.parse(JSON.stringify(exported)));
    expect(parsed).toEqual({ ok: true, value: exported });
  });

  it('rejects unknown fields, bad values and non-exports', async () => {
    const { leg, lookup } = await aTransfer();
    const record = buildOutcomeRecord({
      id: 'x',
      at: T0,
      leg,
      lookup,
      profileId: 'sprint',
      outcome: 'room',
    })!.record;
    const base = buildOutcomeExport([record], T0, '0.1.0');
    const bad = (mutate: (o: Record<string, unknown>) => void): string => {
      const copy = JSON.parse(JSON.stringify(base)) as Record<string, unknown>;
      mutate(copy);
      const result = parseOutcomeExport(copy);
      return result.ok ? 'accepted' : result.error;
    };
    expect(bad((o) => (o['extra'] = 1))).toContain("unknown field 'extra'");
    expect(bad((o) => (o['format_version'] = 2))).toContain('format_version');
    expect(
      bad((o) => ((o['records'] as Record<string, unknown>[])[0]!['outcome'] = 'maybe')),
    ).toContain('records[0].outcome');
    expect(
      bad((o) => ((o['records'] as Record<string, unknown>[])[0]!['spare_s'] = 900)),
    ).toContain('spare_s');
    expect(
      bad((o) => {
        const r = (o['records'] as Record<string, Record<string, unknown>>[])[0]!;
        r['transfer']!['service_date'] = '2026-12-11';
      }),
    ).toContain('service_date');
    expect(parseOutcomeExport([1, 2]).ok).toBe(false);
  });
});
