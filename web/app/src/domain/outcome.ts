/**
 * Outcome log: what happened when you tried a transfer (room / just / missed).
 *
 * Records follow the `OutcomeRecord` contract and are stored on the server (`OutcomeLog`). The
 * transfer and the prediction are those of the search the transfer came from; an outcome logged
 * in live mode also records what live data showed and how old it was then (`live`, see
 * `liveObservationOf` in live.ts). The record also carries when the inbound train arrived as
 * the search had it (`inbound_arrival`): the server's learning loop takes the time of day of the
 * walk from it. The names shown in the history list (`display`) come from the same search and
 * are kept within the server's limits (`OUTCOME_LIMITS`). The server learns from these records;
 * the app only shows what it learned (`domain/calibration.ts`).
 */
import {
  OUTCOME_LIMITS,
  type LiveContext,
  type Outcome,
  type OutcomeDisplay,
  type OutcomeExport,
  type OutcomeRecord,
  type PredictedTransfer,
  type ProfileId,
  type SearchLookup,
  type StoredOutcome,
  type TransferLeg,
  type TransferRef,
} from '@sprinter/contracts';
import type { Epoch } from '../engine/api.ts';
import { t, type Key } from '../i18n/index.ts';
import type { LiveObservation } from './live.ts';
import { PROFILE_ORDER } from './profiles.ts';
import { platformLabel, stationName, tripLabel, tripMode } from './present.ts';

export const OUTCOMES: readonly Outcome[] = ['room', 'just', 'missed'];

const OUTCOME_KEY = {
  room: 'history.outcome.room',
  just: 'history.outcome.just',
  missed: 'history.outcome.missed',
} as const satisfies Record<Outcome, Key>;

/** 'Room to spare', 'Just made it', 'Missed it', in the active language. */
export function outcomeLabel(outcome: Outcome): string {
  return t(OUTCOME_KEY[outcome]);
}

export const SPARE_LIMIT_S = OUTCOME_LIMITS.spareLimitS;

/** A display name the server accepts: no control characters, at most 60 characters. */
export function displayText(value: string): string {
  // eslint-disable-next-line no-control-regex
  const clean = value.replace(/[\x00-\x1f\x7f]/g, ' ').trim();
  const text = clean === '' ? '?' : clean;
  return [...text].slice(0, OUTCOME_LIMITS.displayMaxLength).join('');
}

export function buildOutcomeRecord(args: {
  readonly id: string;
  readonly at: Epoch;
  readonly leg: TransferLeg;
  readonly lookup: SearchLookup;
  readonly profileId: ProfileId;
  readonly outcome: Outcome;
  /** Set when logged in live mode: what live data showed (see `liveObservationOf`). */
  readonly live?: LiveObservation | null;
  /** When the inbound train arrived as the search had it (the ride before the transfer). */
  readonly inboundArrival?: Epoch | null;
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
    inbound_arrival: args.inboundArrival ?? null,
  };
  const b = leg.needed.breakdown;
  // Your own estimate with your profile as set, also when the prediction is the official time
  // (the server learns from it; it never estimates with default profile values).
  const own = leg.personalNeeded?.breakdown;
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
    personal:
      own === undefined
        ? null
        : {
            movement_s: own.onPlatform + own.horizontal + own.vertical,
            fixed_s: own.alight + own.gates,
          },
  };
  const display: OutcomeDisplay = {
    station: displayText(stationName(lookup, leg.complexIdx)),
    fromPlatform: displayText(platformLabel(lookup, fromIdx, tripMode(lookup, leg.inboundTripIdx))),
    toPlatform: displayText(platformLabel(lookup, toIdx, tripMode(lookup, leg.onwardTripIdx))),
    inbound: displayText(tripLabel(lookup, leg.inboundTripIdx)),
    onward: displayText(tripLabel(lookup, leg.onwardTripIdx)),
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
      live: args.live == null ? null : liveContextAt(args.live, args.at),
    },
    display,
  };
}

/** The live context of an outcome logged at `at`: what live data showed, and its age then. */
function liveContextAt(live: LiveObservation, at: Epoch): LiveContext {
  return {
    ...live.context,
    // A phone clock behind the server's would give a negative age: the data is then fresh.
    age_s: live.fetchedAt === null ? null : Math.max(0, at - live.fetchedAt),
  };
}

const DISPLAY_KEYS = ['station', 'fromPlatform', 'toPlatform', 'inbound', 'onward'] as const;

/** Display names an earlier app version stored, cleaned to the server's limits; else null. */
export function legacyDisplay(value: unknown): OutcomeDisplay | null {
  if (typeof value !== 'object' || value === null) {
    return null;
  }
  const v = value as Record<string, unknown>;
  if (!DISPLAY_KEYS.every((k) => typeof v[k] === 'string')) {
    return null;
  }
  const text = (k: (typeof DISPLAY_KEYS)[number]): string => displayText(v[k] as string);
  return {
    station: text('station'),
    fromPlatform: text('fromPlatform'),
    toPlatform: text('toPlatform'),
    inbound: text('inbound'),
    onward: text('onward'),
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
// The server's rules for a record (`OutcomeRecord` in sprinter_contracts/outcome.py), for records
// the app did not just build: outcomes an earlier app version stored on the phone.
// ---------------------------------------------------------------------------------------------

const RECORD_KEYS = [
  'id',
  'at',
  'transfer',
  'profile_id',
  'predicted',
  'outcome',
  'spare_s',
  'live',
];
const LIVE_KEYS = ['platform_code', 'platform_changed', 'available_s', 'needed_s'];
/** Optional in the contract: records without them stay valid. */
const LIVE_OPTIONAL_KEYS = ['age_s', 'movement_s'];
/** Seconds in a record lie within one day (the contract's DAY_S). */
const DAY_S = 86_400;
const TRANSFER_KEYS = [
  'complex_id',
  'from_platform_id',
  'to_platform_id',
  'inbound_trip_id',
  'onward_trip_id',
  'service_date',
  'inbound_arrival',
] as const;
const ID = new RegExp(OUTCOME_LIMITS.idPattern);
const REF = new RegExp(OUTCOME_LIMITS.refIdPattern);
const PLATFORM_CODE = new RegExp(OUTCOME_LIMITS.platformCodePattern);
const TERMS: readonly string[] = OUTCOME_LIMITS.breakdownTerms;

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v) && Math.abs(v) <= DAY_S;
const seconds = (v: unknown): boolean => finite(v) && v >= 0;
const wholeSeconds = (v: unknown): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 && v < 2 ** 32;
const onlyKeys = (v: Record<string, unknown>, keys: readonly string[]): boolean =>
  Object.keys(v).every((k) => keys.includes(k));

function acceptedPersonal(v: unknown): boolean {
  if (v === undefined || v === null) {
    return true;
  }
  return (
    isObj(v) &&
    onlyKeys(v, ['movement_s', 'fixed_s']) &&
    seconds(v['movement_s']) &&
    seconds(v['fixed_s'])
  );
}

function acceptedLive(v: unknown): boolean {
  if (v === undefined || v === null) {
    return true;
  }
  if (
    !isObj(v) ||
    !LIVE_KEYS.every((k) => Object.hasOwn(v, k)) ||
    !onlyKeys(v, [...LIVE_KEYS, ...LIVE_OPTIONAL_KEYS])
  ) {
    return false;
  }
  const code = v['platform_code'];
  const needed = v['needed_s'];
  const movement = v['movement_s'] ?? null;
  const age = v['age_s'] ?? null;
  return (
    (code === null || (typeof code === 'string' && PLATFORM_CODE.test(code))) &&
    typeof v['platform_changed'] === 'boolean' &&
    (v['available_s'] === null || finite(v['available_s'])) &&
    (needed === null || seconds(needed)) &&
    (movement === null || seconds(movement)) &&
    (age === null || wholeSeconds(age))
  );
}

/** The record, when the server's `OutcomeRecord` contract accepts it; else null. */
export function acceptedRecord(v: unknown): OutcomeRecord | null {
  if (!isObj(v) || !onlyKeys(v, RECORD_KEYS)) {
    return null;
  }
  const { id, at, transfer: t, profile_id: profile, predicted: p, outcome } = v;
  const spare = v['spare_s'] ?? null;
  const ok =
    typeof id === 'string' &&
    ID.test(id) &&
    typeof at === 'number' &&
    Number.isInteger(at) &&
    at >= 0 &&
    at < 2 ** 32 &&
    isObj(t) &&
    onlyKeys(t, TRANSFER_KEYS) &&
    TRANSFER_KEYS.slice(0, 5).every((k) => typeof t[k] === 'string' && REF.test(t[k])) &&
    typeof t['service_date'] === 'string' &&
    /^\d{8}$/.test(t['service_date']) &&
    (t['inbound_arrival'] === undefined ||
      t['inbound_arrival'] === null ||
      wholeSeconds(t['inbound_arrival'])) &&
    (PROFILE_ORDER as readonly unknown[]).includes(profile) &&
    (OUTCOMES as readonly unknown[]).includes(outcome) &&
    isObj(p) &&
    onlyKeys(p, ['needed_s', 'available_s', 'breakdown', 'personal']) &&
    seconds(p['needed_s']) &&
    acceptedPersonal(p['personal']) &&
    finite(p['available_s']) &&
    isObj(p['breakdown']) &&
    Object.entries(p['breakdown']).every(([k, n]) => TERMS.includes(k) && finite(n)) &&
    (spare === null ||
      (typeof spare === 'number' && Number.isInteger(spare) && Math.abs(spare) <= SPARE_LIMIT_S)) &&
    acceptedLive(v['live']);
  return ok ? (v as unknown as OutcomeRecord) : null;
}
