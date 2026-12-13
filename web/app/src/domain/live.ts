/**
 * Live mode: decide GO / TIGHT / NO-GO / STALE for one transfer from what /api/live says.
 *
 * Rules, in order (each is a deliberate choice; see docs/app.md):
 * 1. STALE when there is no live data, a train is missing from it, or it is older than 60 s.
 *    STALE is never GO, whatever the numbers say.
 * 2. NO-GO when either train is cancelled at the station, or boarding has already closed (at the
 *    whistle when the profile respects it, else at the departure).
 * 6. When the profile does not respect the whistle (decision M11) and the slack is shorter than
 *    the operator's door-close lead, or the whistle has already gone, the whistle warning is
 *    shown (`afterWhistle`).
 * 3. If the onward platform changed, the walking estimate is redone for the new platform. Until
 *    that estimate exists (or if none can be made), the best possible answer is TIGHT.
 * 4. Otherwise: slack < 0 → NO-GO; slack < 30 s → TIGHT; else GO.
 * 5. A side without live data (e.g. metro, which has no train number) caps the answer at TIGHT.
 *
 * "Slack" = (onward departure − inbound arrival) − the time you need. The time you need is your
 * own personal estimate (`TransferLeg.personalNeeded`, never NS's official time), so it includes
 * the operator's door-close lead exactly when the profile respects it: GO then means you board
 * before the whistle with time to spare by Sprinter's estimate. It is never a promise.
 */
import {
  OUTCOME_LIMITS,
  type LiveContext,
  type LiveRequest,
  type LiveResponse,
  type LiveStop,
  type LiveTrainState,
} from '@sprinter/contracts';
import type { Epoch, Seconds } from '../engine/api.ts';
import { WHISTLE_WARNING } from './present.ts';

export const LIVE_POLL_INTERVAL_MS = 15_000;
/** Live data older than this is STALE (never GO). */
export const STALE_AFTER_S = 60;
/** Minimum slack for GO; below it (but ≥ 0) the answer is TIGHT. */
export const GO_MIN_SLACK_S = 30;

export interface LiveTarget {
  readonly serviceDate: string;
  /** IFF code of the transfer station ('ut'), used to find the stop in live data. */
  readonly stationCode: string | null;
  readonly stationName: string;
  readonly inbound: {
    readonly label: string;
    readonly trainNumber: string | null;
    readonly plannedArrival: Epoch;
  };
  readonly onward: {
    readonly label: string;
    readonly trainNumber: string | null;
    readonly plannedDeparture: Epoch;
    readonly plannedPlatform: string | null;
  };
  /** Sprinter's estimate of the time you need (planned platforms). */
  readonly neededS: Seconds;
  readonly doorLeadS: Seconds;
  /** The profile's whistle setting (decision M11); `neededS` includes the lead only when true. */
  readonly respectDoorCloseLead: boolean;
}

export type Verdict = 'GO' | 'TIGHT' | 'NO-GO' | 'STALE';

export interface LiveAssessment {
  readonly verdict: Verdict;
  /** Why, most important first. Always non-empty. */
  readonly reasons: readonly string[];
  /** Age of the oldest live train state used; null when there is none. */
  readonly ageS: Seconds | null;
  /** When the oldest live train state used was fetched (`fetched_at`); null when there is none. */
  readonly fetchedAt: Epoch | null;
  readonly inboundArrival: Epoch;
  readonly onwardDeparture: Epoch;
  readonly boardingClosesAt: Epoch;
  readonly inboundDelayS: Seconds | null;
  readonly onwardDelayS: Seconds | null;
  readonly neededS: Seconds | null;
  /** After a platform change: the movement of the re-estimate; null otherwise or without one. */
  readonly movementS: Seconds | null;
  readonly slackS: Seconds | null;
  /** Onward departure minus inbound arrival when live data lists either train at the station. */
  readonly liveAvailableS: Seconds | null;
  /** You would board after the whistle (only when the profile does not respect it). */
  readonly afterWhistle: boolean;
  readonly platform: {
    /** The platform shown: the live one, else the planned one. */
    readonly code: string | null;
    /** The platform the live data names (actual, else its planned); null when none. */
    readonly liveCode: string | null;
    readonly changed: boolean;
    readonly confirmed: boolean;
  };
}

const TRAIN_NUMBER = /^\d{1,6}$/;

/** The POST body for /api/live, or null when neither train has a usable train number. */
export function liveRequestFor(target: LiveTarget): LiveRequest | null {
  const numbers = [target.inbound.trainNumber, target.onward.trainNumber].filter(
    (n): n is string => n !== null && TRAIN_NUMBER.test(n),
  );
  const [first, second] = [...new Set(numbers)];
  if (first === undefined || !/^\d{8}$/.test(target.serviceDate)) {
    return null;
  }
  return {
    service_date: target.serviceDate,
    train_numbers: second === undefined ? [first] : [first, second],
  };
}

const norm = (code: string): string => code.trim().toLowerCase();

function stopAt(state: LiveTrainState | undefined, code: string | null): LiveStop | undefined {
  if (state === undefined || code === null) {
    return undefined;
  }
  return state.stops.find((s) => norm(s.station_code) === norm(code));
}

function delay(actual: number | null, planned: number | null): Seconds | null {
  return actual === null || planned === null ? null : actual - planned;
}

export function assessLive(input: {
  readonly target: LiveTarget;
  readonly response: LiveResponse | null;
  readonly now: Epoch;
  /** After a platform change: undefined = not computed yet, null = no estimate possible. */
  readonly reestimatedNeededS?: Seconds | null | undefined;
  /** That re-estimate's movement (along the platforms plus the path); null or absent: none. */
  readonly reestimatedMovementS?: Seconds | null | undefined;
}): LiveAssessment {
  const { target: t, response, now } = input;
  const stateOf = (n: string | null): LiveTrainState | undefined =>
    n === null ? undefined : response?.trains.find((s) => s.train_number === n);
  const inState = stateOf(t.inbound.trainNumber);
  const outState = stateOf(t.onward.trainNumber);
  const inStop = stopAt(inState, t.stationCode);
  const outStop = stopAt(outState, t.stationCode);

  const inboundArrival =
    inStop?.actual_arrival ?? inStop?.planned_arrival ?? t.inbound.plannedArrival;
  const onwardDeparture =
    outStop?.actual_departure ?? outStop?.planned_departure ?? t.onward.plannedDeparture;
  const boardingClosesAt = onwardDeparture - t.doorLeadS;
  const lastBoarding = t.respectDoorCloseLead ? boardingClosesAt : onwardDeparture;
  const used = [inState, outState].filter((s): s is LiveTrainState => s !== undefined);
  const fetchedAt = used.length === 0 ? null : Math.min(...used.map((s) => s.fetched_at));
  const ageS = fetchedAt === null ? null : now - fetchedAt;
  const fresh = ageS !== null && ageS <= STALE_AFTER_S;

  const liveCode = outStop?.actual_platform ?? outStop?.planned_platform ?? null;
  const code = liveCode ?? t.onward.plannedPlatform;
  const changed =
    code !== null &&
    t.onward.plannedPlatform !== null &&
    norm(code) !== norm(t.onward.plannedPlatform);
  const neededS = changed ? (input.reestimatedNeededS ?? null) : t.neededS;
  const availableS = onwardDeparture - inboundArrival;
  const slackS = neededS === null ? null : availableS - neededS;
  const afterWhistle =
    !t.respectDoorCloseLead &&
    ((slackS !== null && slackS < t.doorLeadS) || now >= boardingClosesAt);

  const base = {
    ageS,
    fetchedAt,
    inboundArrival,
    onwardDeparture,
    boardingClosesAt,
    inboundDelayS: delay(inStop?.actual_arrival ?? null, inStop?.planned_arrival ?? null),
    onwardDelayS: delay(outStop?.actual_departure ?? null, outStop?.planned_departure ?? null),
    neededS,
    movementS: changed ? (input.reestimatedMovementS ?? null) : null,
    slackS,
    liveAvailableS: inStop === undefined && outStop === undefined ? null : availableS,
    afterWhistle,
    platform: { code, liveCode, changed, confirmed: fresh && liveCode !== null },
  };
  const verdict = (v: Verdict, ...reasons: string[]): LiveAssessment => ({
    ...base,
    verdict: v,
    reasons: afterWhistle && v !== 'NO-GO' ? [...reasons, WHISTLE_WARNING] : reasons,
  });

  // 1. Is the data good enough to say anything?
  const requested = liveRequestFor(t)?.train_numbers ?? [];
  if (requested.length === 0) {
    return verdict('STALE', 'No live data exists for these trains (metro or no train number).');
  }
  if (response === null) {
    return verdict('STALE', 'Waiting for live data…');
  }
  const missing = requested.find((n) => stateOf(n) === undefined);
  if (missing !== undefined) {
    return verdict('STALE', `No live data for train ${missing}.`);
  }
  if (!fresh) {
    return verdict('STALE', `Live data is ${ageS ?? '?'} s old (more than ${STALE_AFTER_S} s).`);
  }
  for (const [state, stop] of [
    [inState, inStop],
    [outState, outStop],
  ] as const) {
    if (state !== undefined && stop === undefined) {
      return verdict('STALE', `Train ${state.train_number} lists no stop at ${t.stationName}.`);
    }
  }

  // 2. Hard stops.
  if (outStop?.cancelled === true) {
    return verdict('NO-GO', `${t.onward.label} is cancelled at ${t.stationName}.`);
  }
  if (inStop?.cancelled === true) {
    return verdict('NO-GO', `${t.inbound.label} does not call at ${t.stationName}.`);
  }
  if (now >= lastBoarding) {
    return verdict(
      'NO-GO',
      t.respectDoorCloseLead
        ? 'Boarding has closed for the onward train.'
        : 'The onward train is leaving now.',
    );
  }

  // 3. Platform change without a fresh estimate: never GO.
  const notes: string[] = [];
  if (t.inbound.trainNumber === null || t.onward.trainNumber === null) {
    notes.push('One side has no live data (metro): planned times used.');
  }
  if (slackS === null) {
    if (availableS - t.neededS < 0) {
      return verdict('NO-GO', `Platform changed to ${code ?? '?'}; not enough time even before.`);
    }
    const why =
      input.reestimatedNeededS === undefined
        ? `Platform changed to ${code ?? '?'}: re-estimating the walk…`
        : `Platform changed to ${code ?? '?'}: no estimate for the new walk.`;
    return verdict('TIGHT', why, ...notes);
  }

  // 4. The numbers.
  const spare = Math.round(slackS);
  if (slackS < 0) {
    return verdict('NO-GO', `Not enough time: ${-spare} s short by Sprinter's estimate.`, ...notes);
  }
  const changeNote = changed ? [`Platform changed to ${code ?? '?'} (estimate redone).`] : [];
  if (slackS < GO_MIN_SLACK_S) {
    return verdict(
      'TIGHT',
      `Only ${spare} s to spare by Sprinter's estimate.`,
      ...changeNote,
      ...notes,
    );
  }
  if (notes.length > 0) {
    return verdict(
      'TIGHT',
      `${spare} s to spare, but not all of it is live.`,
      ...changeNote,
      ...notes,
    );
  }
  return verdict('GO', `${spare} s to spare by Sprinter's estimate.`, ...changeNote);
}

// ---------------------------------------------------------------------------------------------
// Parsing what the server sends (never trust the wire blindly)
// ---------------------------------------------------------------------------------------------

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const isEpochOrNull = (v: unknown): v is number | null =>
  v === null || (typeof v === 'number' && Number.isInteger(v) && v >= 0 && v < 2 ** 32);
const isShortStringOrNull = (v: unknown, max: number): v is string | null =>
  v === null || (typeof v === 'string' && v.length <= max);

function parseStop(v: unknown): LiveStop | null {
  if (!isObj(v) || typeof v['station_code'] !== 'string' || v['station_code'].length === 0) {
    return null;
  }
  const pa = v['planned_arrival'] ?? null;
  const aa = v['actual_arrival'] ?? null;
  const pd = v['planned_departure'] ?? null;
  const ad = v['actual_departure'] ?? null;
  const pp = v['planned_platform'] ?? null;
  const ap = v['actual_platform'] ?? null;
  const cancelled = v['cancelled'] ?? false;
  if (
    !isEpochOrNull(pa) ||
    !isEpochOrNull(aa) ||
    !isEpochOrNull(pd) ||
    !isEpochOrNull(ad) ||
    !isShortStringOrNull(pp, 16) ||
    !isShortStringOrNull(ap, 16) ||
    typeof cancelled !== 'boolean'
  ) {
    return null;
  }
  return {
    station_code: v['station_code'].slice(0, 16),
    planned_arrival: pa,
    actual_arrival: aa,
    planned_departure: pd,
    actual_departure: ad,
    planned_platform: pp,
    actual_platform: ap,
    cancelled,
  };
}

function parseTrain(v: unknown): LiveTrainState | null {
  if (!isObj(v) || !Array.isArray(v['stops']) || v['stops'].length > 500) {
    return null;
  }
  const trainNumber = v['train_number'];
  const serviceDate = v['service_date'];
  const fetchedAt = v['fetched_at'];
  const source = v['source'];
  if (
    typeof trainNumber !== 'string' ||
    !TRAIN_NUMBER.test(trainNumber) ||
    typeof serviceDate !== 'string' ||
    !/^\d{8}$/.test(serviceDate) ||
    typeof fetchedAt !== 'number' ||
    !isEpochOrNull(fetchedAt) ||
    (source !== 'ns' && source !== 'ovapi')
  ) {
    return null;
  }
  const stops = v['stops'].map(parseStop);
  if (stops.some((s) => s === null)) {
    return null;
  }
  return {
    train_number: trainNumber,
    service_date: serviceDate,
    fetched_at: fetchedAt,
    source,
    stops: stops as LiveStop[],
  };
}

/** A validated copy of a /api/live response, or null if it doesn't match the contract. */
export function parseLiveResponse(data: unknown): LiveResponse | null {
  if (!isObj(data) || !Array.isArray(data['trains']) || data['trains'].length > 10) {
    return null;
  }
  const trains = data['trains'].map(parseTrain);
  return trains.some((t) => t === null) ? null : { trains: trains as LiveTrainState[] };
}

const PLATFORM_CODE = new RegExp(OUTCOME_LIMITS.platformCodePattern);

/**
 * What live mode shows for an outcome logged there. `context` is `OutcomeRecord.live` without
 * the data's age: the platform the live data names, whether it differs from the plan, the live
 * available time, and the server's re-estimate of the time needed after a change and its
 * movement with your profile (null without one). `fetchedAt` is when the oldest live train state used was fetched (null without live
 * data); `buildOutcomeRecord` turns it into the age at the moment the outcome is logged.
 */
export interface LiveObservation {
  readonly context: Omit<LiveContext, 'age_s'>;
  readonly fetchedAt: Epoch | null;
}

export function liveObservationOf(a: LiveAssessment): LiveObservation {
  const code = a.platform.liveCode;
  return {
    context: {
      platform_code: code !== null && PLATFORM_CODE.test(code) ? code : null,
      platform_changed: a.platform.changed,
      available_s: a.liveAvailableS,
      needed_s: a.platform.changed ? a.neededS : null,
      movement_s: a.platform.changed ? a.movementS : null,
    },
    fetchedAt: a.fetchedAt,
  };
}
