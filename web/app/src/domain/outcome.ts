/**
 * Outcome log: what happened when you tried a transfer (room / just / missed).
 *
 * Records follow the `OutcomeRecord` contract exactly, so an export can be read by the Python
 * side (which rejects unknown fields). They stay on the phone; export and import happen only
 * when you press the button. Calibration from these records is Phase 5.
 */
import type {
  Outcome,
  OutcomeExport,
  OutcomeRecord,
  PredictedTransfer,
  ProfileId,
  TransferRef,
} from '@sprinter/contracts';
import type { Epoch, TransferLeg } from '@sprinter/engine';
import type { SearchLookup } from '../engine/api.ts';
import { platformLabel, stationName, tripLabel } from './present.ts';

export const OUTCOMES: readonly Outcome[] = ['room', 'just', 'missed'];

export const OUTCOME_LABEL: Readonly<Record<Outcome, string>> = {
  room: 'Room to spare',
  just: 'Just made it',
  missed: 'Missed it',
};

export const SPARE_LIMIT_S = 600;

/** Names shown in the history list. Stored next to the record on the phone, never exported. */
export interface OutcomeDisplay {
  readonly station: string;
  readonly fromPlatform: string;
  readonly toPlatform: string;
  readonly inbound: string;
  readonly onward: string;
}

export interface StoredOutcome {
  readonly record: OutcomeRecord;
  readonly display: OutcomeDisplay | null;
}

export function buildOutcomeRecord(args: {
  readonly id: string;
  readonly at: Epoch;
  readonly leg: TransferLeg;
  readonly lookup: SearchLookup;
  readonly profileId: ProfileId;
  readonly outcome: Outcome;
}): StoredOutcome | null {
  const { leg, lookup } = args;
  const complex = lookup.complexes[leg.complexIdx];
  const fromIdx = leg.from.actualIdx ?? leg.from.plannedIdx;
  const toIdx = leg.to.actualIdx ?? leg.to.plannedIdx;
  const from = lookup.platforms[fromIdx];
  const to = lookup.platforms[toIdx];
  const inbound = lookup.trips[leg.inboundTripIdx];
  const onward = lookup.trips[leg.onwardTripIdx];
  if (!complex || !from || !to || !inbound || !onward) {
    return null;
  }
  const transfer: TransferRef = {
    complex_id: complex.id,
    from_platform_id: from.id,
    to_platform_id: to.id,
    inbound_trip_id: inbound.id,
    onward_trip_id: onward.id,
    service_date: inbound.serviceDate,
  };
  const b = leg.needed.breakdown;
  const predicted: PredictedTransfer = {
    needed_s: leg.needed.seconds,
    available_s: leg.availableS,
    breakdown: {
      alight: b.alight,
      on_platform: b.onPlatform,
      horizontal: b.horizontal,
      vertical: b.vertical,
      gates: b.gates,
      door_lead: b.doorLead,
      reserve: b.reserve,
      calibration: b.calibration,
    },
  };
  return {
    record: {
      id: args.id,
      at: args.at,
      transfer,
      profile_id: args.profileId,
      predicted,
      outcome: args.outcome,
      spare_s: null,
    },
    display: {
      station: stationName(lookup, leg.complexIdx),
      fromPlatform: platformLabel(lookup, fromIdx),
      toPlatform: platformLabel(lookup, toIdx),
      inbound: tripLabel(lookup, leg.inboundTripIdx),
      onward: tripLabel(lookup, leg.onwardTripIdx),
    },
  };
}

/** Parse what you typed as "seconds to spare". Empty = not given. */
export function parseSpare(value: string): { ok: true; value: number | null } | { ok: false } {
  const trimmed = value.trim();
  if (trimmed === '') {
    return { ok: true, value: null };
  }
  if (!/^[-−]?\d{1,3}$/.test(trimmed)) {
    return { ok: false };
  }
  const n = Number(trimmed.replace('−', '-'));
  return Math.abs(n) <= SPARE_LIMIT_S ? { ok: true, value: n } : { ok: false };
}

export function buildOutcomeExport(
  records: readonly OutcomeRecord[],
  exportedAt: Epoch,
  appVersion: string,
): OutcomeExport {
  return {
    format_version: 1,
    exported_at: exportedAt,
    app_version: appVersion,
    records: [...records],
  };
}

// ---------------------------------------------------------------------------------------------
// Import validation: a hand-picked file is untrusted input.
// ---------------------------------------------------------------------------------------------

export const MAX_IMPORT_BYTES = 5_000_000;
const MAX_RECORDS = 20_000;
const PROFILES: readonly ProfileId[] = ['relaxed', 'brisk', 'running', 'sprint'];

class ImportError extends Error {}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

function onlyKeys(v: Record<string, unknown>, allowed: readonly string[], where: string): void {
  const extra = Object.keys(v).find((k) => !allowed.includes(k));
  if (extra !== undefined) {
    throw new ImportError(`${where}: unknown field '${extra.slice(0, 40)}'`);
  }
}

function str(v: unknown, where: string, pattern?: RegExp): string {
  if (typeof v !== 'string' || v.length === 0 || v.length > 200) {
    throw new ImportError(`${where}: expected a non-empty text`);
  }
  if (pattern !== undefined && !pattern.test(v)) {
    throw new ImportError(`${where}: unexpected format`);
  }
  return v;
}

function epoch(v: unknown, where: string): number {
  if (typeof v !== 'number' || !Number.isInteger(v) || v < 0 || v >= 2 ** 32) {
    throw new ImportError(`${where}: expected UTC epoch seconds`);
  }
  return v;
}

function finite(v: unknown, where: string): number {
  if (typeof v !== 'number' || !Number.isFinite(v)) {
    throw new ImportError(`${where}: expected a number`);
  }
  return v;
}

function parseRecord(v: unknown, where: string): OutcomeRecord {
  if (!isObj(v)) {
    throw new ImportError(`${where}: expected an object`);
  }
  onlyKeys(v, ['id', 'at', 'transfer', 'profile_id', 'predicted', 'outcome', 'spare_s'], where);
  const t = v['transfer'];
  if (!isObj(t)) {
    throw new ImportError(`${where}.transfer: expected an object`);
  }
  const tKeys = [
    'complex_id',
    'from_platform_id',
    'to_platform_id',
    'inbound_trip_id',
    'onward_trip_id',
    'service_date',
  ] as const;
  onlyKeys(t, tKeys, `${where}.transfer`);
  const p = v['predicted'];
  if (!isObj(p)) {
    throw new ImportError(`${where}.predicted: expected an object`);
  }
  onlyKeys(p, ['needed_s', 'available_s', 'breakdown'], `${where}.predicted`);
  const b = p['breakdown'];
  if (!isObj(b) || Object.keys(b).length > 20) {
    throw new ImportError(`${where}.predicted.breakdown: expected an object`);
  }
  const breakdown: Record<string, number> = {};
  for (const [k, n] of Object.entries(b)) {
    breakdown[str(k, `${where}.predicted.breakdown key`)] = finite(n, `${where}.breakdown.${k}`);
  }
  const neededS = finite(p['needed_s'], `${where}.predicted.needed_s`);
  if (neededS < 0) {
    throw new ImportError(`${where}.predicted.needed_s: must not be negative`);
  }
  const profile = v['profile_id'];
  if (!PROFILES.includes(profile as ProfileId)) {
    throw new ImportError(`${where}.profile_id: unknown profile`);
  }
  const outcome = v['outcome'];
  if (!OUTCOMES.includes(outcome as Outcome)) {
    throw new ImportError(`${where}.outcome: expected room, just or missed`);
  }
  const spare = v['spare_s'] ?? null;
  if (
    spare !== null &&
    (typeof spare !== 'number' || !Number.isInteger(spare) || Math.abs(spare) > SPARE_LIMIT_S)
  ) {
    throw new ImportError(`${where}.spare_s: expected whole seconds between −600 and 600`);
  }
  return {
    id: str(v['id'], `${where}.id`),
    at: epoch(v['at'], `${where}.at`),
    transfer: {
      complex_id: str(t['complex_id'], `${where}.transfer.complex_id`),
      from_platform_id: str(t['from_platform_id'], `${where}.transfer.from_platform_id`),
      to_platform_id: str(t['to_platform_id'], `${where}.transfer.to_platform_id`),
      inbound_trip_id: str(t['inbound_trip_id'], `${where}.transfer.inbound_trip_id`),
      onward_trip_id: str(t['onward_trip_id'], `${where}.transfer.onward_trip_id`),
      service_date: str(t['service_date'], `${where}.transfer.service_date`, /^\d{8}$/),
    },
    profile_id: profile as ProfileId,
    predicted: {
      needed_s: neededS,
      available_s: finite(p['available_s'], `${where}.predicted.available_s`),
      breakdown,
    },
    outcome: outcome as Outcome,
    spare_s: spare,
  };
}

/** Validate an imported OutcomeExport. Unknown fields are errors, as on the Python side. */
export function parseOutcomeExport(
  data: unknown,
): { ok: true; value: OutcomeExport } | { ok: false; error: string } {
  try {
    if (!isObj(data)) {
      throw new ImportError('not a Sprinter outcome export');
    }
    onlyKeys(data, ['format_version', 'exported_at', 'app_version', 'records'], 'file');
    if (data['format_version'] !== undefined && data['format_version'] !== 1) {
      throw new ImportError('unsupported format_version');
    }
    const records = data['records'];
    if (!Array.isArray(records) || records.length > MAX_RECORDS) {
      throw new ImportError('records: expected a list');
    }
    return {
      ok: true,
      value: {
        format_version: 1,
        exported_at: epoch(data['exported_at'], 'exported_at'),
        app_version: str(data['app_version'], 'app_version'),
        records: records.map((r, i) => parseRecord(r, `records[${i}]`)),
      },
    };
  } catch (e) {
    if (e instanceof ImportError) {
      return { ok: false, error: e.message };
    }
    throw e;
  }
}
