/**
 * What a chance depends on (risk drivers) and what a transfer estimate assumes, in the active
 * language. The server sends each as a code with parameters, next to an English sentence
 * (decision D27); this module writes the sentence from the code and parameters
 * (`i18n/<language>/explain.ts`).
 *
 * Every code the contracts list has a text: the maps below are typed over all codes, so a new
 * code without one does not compile. At run time the server's English sentence (`detail`,
 * `text`) is shown instead whenever the app cannot write the code's own: a code it does not
 * know (a newer server), a parameter missing or of another type, or a value it has no word for
 * (a new delay level, path source or mode). Nothing the server sends can break the screen.
 */
import type {
  Assumption,
  AssumptionCode,
  DelayLevel,
  GeometrySource,
  LineDelayLevel,
  Mode,
  RiskDriver,
  RiskDriverCode,
} from '@sprinter/contracts';
import { ASSUMPTION_PARAMS, RISK_DRIVER_PARAMS } from '@sprinter/contracts';
import { localeTag, t, type Key } from '../i18n/index.ts';
import { outcomesText } from './calibration.ts';
import { formatClock, formatDuration, formatSignedSeconds } from './time.ts';

/** Thrown when a value has no word in the app; the caller shows the server's sentence. */
class Unwritable extends Error {}

/** The message key for `value` in `map`; throws `Unwritable` for a value the map lacks. */
function word<M extends Readonly<Record<string, Key>>>(map: M, value: unknown): M[keyof M] {
  if (typeof value === 'string' && Object.prototype.hasOwnProperty.call(map, value)) {
    return map[value as keyof M];
  }
  throw new Unwritable();
}

/** The time of day a delay history or a learned correction is for, in words. */
const WHEN = {
  'weekday-peak': 'explain.when.weekdayPeak',
  'weekday-offpeak': 'explain.when.weekdayOffpeak',
  weekend: 'explain.when.weekend',
} as const satisfies Record<TimeBucket, Key>;

/** 'on weekdays at peak hours'; 'at this time of day' when the bucket is null or unknown. */
function when(bucket: unknown): string {
  return typeof bucket === 'string' && Object.prototype.hasOwnProperty.call(WHEN, bucket)
    ? t(WHEN[bucket as TimeBucket])
    : t('explain.when.unknown');
}

/** The delay history's level in words, with its time of day where it has one. */
function level(value: unknown, bucket: unknown): string {
  switch (value as DelayLevel) {
    case 'series_station_bucket':
      return t('explain.level.seriesStationBucket', { when: when(bucket) });
    case 'station_bucket':
      return t('explain.level.stationBucket', { when: when(bucket) });
    case 'station':
      return t('explain.level.station');
    case 'global':
      return t('explain.level.global');
    default:
      throw new Unwritable();
  }
}

/** A metro, tram or bus line's delay history's level in words, with its time of day where it
 * has one. */
function lineLevel(value: unknown, bucket: unknown): string {
  switch (value as LineDelayLevel) {
    case 'line_stop_bucket':
      return t('explain.lineLevel.lineStopBucket', { when: when(bucket) });
    case 'line_stop':
      return t('explain.lineLevel.lineStop');
    case 'line_bucket':
      return t('explain.lineLevel.lineBucket', { when: when(bucket) });
    case 'line':
      return t('explain.lineLevel.line');
    default:
      throw new Unwritable();
  }
}

const GEOMETRY = {
  osm: 'explain.geometry.osm',
  'osm+manual': 'explain.geometry.osmManual',
  heuristic: 'explain.geometry.heuristic',
} as const satisfies Record<GeometrySource, Key>;

/** '45 s': seconds, whole. Transfer times stay in seconds, where a minute would hide the gap. */
const seconds = (s: number): string => t('time.seconds', { n: Math.round(s) });

const MODE = {
  rail: 'results.mode.rail',
  metro: 'results.mode.metro',
  tram: 'results.mode.tram',
  bus: 'results.mode.bus',
  ferry: 'results.mode.ferry',
} as const satisfies Record<Mode, Key>;

/** 'train', 'metro' (in a sentence): the mode's name in lower case. */
const mode = (m: Mode): string => t(word(MODE, m)).toLocaleLowerCase(localeTag());

type TimeBucket = 'weekday-peak' | 'weekday-offpeak' | 'weekend';

type DriverParams<C extends RiskDriverCode> = Extract<RiskDriver, { code: C }>['params'];
type AssumptionParams<C extends AssumptionCode> = Extract<Assumption, { code: C }>['params'];

/** 'from NS' or 'from the stop boards (OpenStreetMap)', after "the train's position". */
function positionFrom(value: unknown): string {
  if (value === 'ns') {
    return t('explain.coach.fromNs');
  }
  if (value === 'stop-board') {
    return t('explain.coach.fromStopBoards');
  }
  throw new Unwritable();
}

const DRIVER: { readonly [C in RiskDriverCode]: (p: DriverParams<C>) => string } = {
  'inbound-delay.history': (p) =>
    t('explain.driver.inboundDelayHistory', {
      level: level(p.level, p.bucket),
      count: p.samples,
    }),
  'inbound-delay.line-history': (p) =>
    t('explain.driver.inboundDelayLineHistory', {
      level: lineLevel(p.level, p.bucket),
      count: p.samples,
    }),
  'inbound-delay.realtime': (p) =>
    t('explain.driver.inboundDelayRealtime', { delay: formatDuration(p.delayS) }),
  'model-uncertainty': (p) =>
    t('explain.driver.modelUncertainty', {
      sigma: seconds(p.sigmaS),
      geometry: t(word(GEOMETRY, p.geometry)),
    }),
  'heuristic-geometry.no-outcomes': () => t('explain.driver.heuristicNoOutcomes'),
  'heuristic-geometry.few-outcomes': () => t('explain.driver.heuristicFewOutcomes'),
  'no-delay-history.no-model': () => t('explain.driver.noDelayModel'),
  'no-delay-history.metro': () => t('explain.driver.noDelayMetro'),
  'no-delay-history.tram': () => t('explain.driver.noDelayTram'),
  'no-delay-history.bus': () => t('explain.driver.noDelayBus'),
  'no-delay-history.other-mode': (p) =>
    t('explain.driver.noDelayOtherMode', { mode: mode(p.mode) }),
  'no-delay-history.no-entry': () => t('explain.driver.noDelayEntry'),
  'platform-not-confirmed': () => t('explain.driver.platformNotConfirmed'),
  'platform-change-likely': (p) =>
    t('explain.driver.platformChangeLikely', { percent: Math.round(p.percent) }),
  'lift-required': () => t('explain.driver.liftRequired'),
  'official-change-not-allowed': () => t('explain.driver.officialChangeNotAllowed'),
  'onward-may-wait': () => t('explain.driver.onwardMayWait'),
  'realtime-stale': (p) => t('explain.driver.realtimeStale', { age: seconds(p.ageS) }),
  'official-only.designated': (p) =>
    t('explain.driver.officialOnlyDesignated', {
      needed: seconds(p.personalS),
      available: seconds(p.availableS),
    }),
  'official-only.designated-no-path': () => t('explain.driver.officialOnlyDesignatedNoPath'),
  'official-only.change-time': (p) =>
    t('explain.driver.officialOnlyChangeTime', {
      official: seconds(p.officialS),
      needed: seconds(p.personalS),
      available: seconds(p.availableS),
    }),
  'official-only.change-time-no-path': (p) =>
    t('explain.driver.officialOnlyChangeTimeNoPath', { official: seconds(p.officialS) }),
  'boards-after-whistle': (p) =>
    t('explain.driver.boardsAfterWhistle', { into: seconds(p.intoS), lead: seconds(p.leadS) }),
  'estimate-short': (p) => t('explain.driver.estimateShort', { short: seconds(p.shortS) }),
  'position-unvalidated': (p) =>
    t('explain.driver.positionUnvalidated', { source: positionFrom(p.source) }),
  'bus-time-approximate': () => t('explain.driver.busTimeApproximate'),
  'level-crossing': () => t('explain.driver.levelCrossing'),
};

/** Where a train's position comes from, in a sentence. */
function source(value: unknown): string {
  if (value === 'ns') {
    return t('explain.coach.sourceNs');
  }
  if (value === 'stop-board') {
    return t('explain.coach.sourceStopBoards');
  }
  throw new Unwritable();
}

const ASSUMPTION: { readonly [C in AssumptionCode]: (p: AssumptionParams<C>) => string } = {
  'best-door': () => t('explain.assumption.bestDoor'),
  coach: (p) =>
    t('explain.assumption.coach', {
      coach: p.coach,
      coaches: p.coaches,
      unit: p.unit === null ? '' : t('explain.coach.unit', { unit: p.unit, units: p.units }),
      source: source(p.source),
    }),
  'onward-door': (p) =>
    t('explain.assumption.onwardDoor', {
      unit:
        p.unit !== null
          ? t('explain.coach.onwardUnit', { unit: p.unit, units: p.units })
          : p.coach !== null
            ? t('explain.coach.onwardCoach', { coach: p.coach })
            : '',
      source: source(p.source),
    }),
  'heuristic-geometry': () => t('explain.assumption.heuristicGeometry'),
  lift: () => t('explain.assumption.lift'),
  gates: (p) => t('explain.assumption.gates', { seconds: seconds(p.seconds) }),
  'learned.speed': (p) =>
    t('explain.assumption.learnedSpeed', {
      factor: p.speedFactor,
      outcomes: outcomesText(p.speedOutcomes),
    }),
  'learned.speed-and-pair': (p) =>
    t('explain.assumption.learnedSpeedAndPair', {
      factor: p.speedFactor,
      outcomes: outcomesText(p.speedOutcomes),
      correction: formatSignedSeconds(p.pairCorrectionS),
      when: when(p.bucket),
      pairOutcomes: outcomesText(p.pairOutcomes),
    }),
  'calibration-wait': (p) =>
    t('explain.assumption.calibrationWait', { wait: seconds(p.waitS), time: formatClock(p.until) }),
  'official.designated': () => t('explain.assumption.officialDesignated'),
  'official.timed': () => t('explain.assumption.officialTimed'),
  'official.minimum': (p) =>
    t('explain.assumption.officialMinimum', { seconds: seconds(p.seconds) }),
  'official.station-time': (p) =>
    t('explain.assumption.officialStationTime', {
      seconds: seconds(p.seconds),
      station: p.stationName,
    }),
  'official.default-for-mode': (p) =>
    t('explain.assumption.officialDefaultForMode', {
      seconds: seconds(p.seconds),
      mode: mode(p.mode),
    }),
  'official.default-between-modes': (p) =>
    t('explain.assumption.officialDefaultBetweenModes', {
      seconds: seconds(p.seconds),
      fromMode: mode(p.fromMode),
      toMode: mode(p.toMode),
    }),
  'official.relaxed-floor': (p) =>
    t('explain.assumption.officialRelaxedFloor', {
      seconds: seconds(p.seconds),
      default: seconds(p.defaultS),
    }),
};

/**
 * The writers as maps from code to function. A code from the server is only ever looked up in
 * these maps, never used as a property name, so no code can reach anything but a writer.
 */
const DRIVER_TEXT: ReadonlyMap<string, (p: RiskDriver['params']) => string> = new Map(
  Object.entries(DRIVER) as [string, (p: RiskDriver['params']) => string][],
);
const ASSUMPTION_TEXT: ReadonlyMap<string, (p: Assumption['params']) => string> = new Map(
  Object.entries(ASSUMPTION) as [string, (p: Assumption['params']) => string][],
);

/** Parameters that may be null (the server says so in its catalogue). */
const NULLABLE: ReadonlySet<string> = new Set(['bucket', 'trainNumber', 'unit', 'coach']);

/** Every parameter the code names is there, a finite number or text (null where allowed). */
function complete(params: unknown, names: readonly string[]): boolean {
  if (typeof params !== 'object' || params === null) {
    return false;
  }
  const values = params as Readonly<Record<string, unknown>>;
  return names.every((name) => {
    const v = values[name];
    return (
      Object.prototype.hasOwnProperty.call(values, name) &&
      ((typeof v === 'number' && Number.isFinite(v)) ||
        typeof v === 'string' ||
        (v === null && NULLABLE.has(name)))
    );
  });
}

/** The text `write` gives, or `fallback` when it fails or leaves a value it could not write. */
function safely(write: () => string, fallback: string): string {
  try {
    const text = write();
    return /NaN|undefined|Infinity|\{\w+\}/.test(text) ? fallback : text;
  } catch {
    return fallback;
  }
}

/** A risk driver in the active language; the server's English `detail` when the app cannot. */
export function riskDriverText(d: RiskDriver): string {
  const write = DRIVER_TEXT.get(d.code);
  if (write === undefined || !complete(d.params, RISK_DRIVER_PARAMS[d.code])) {
    return d.detail;
  }
  return safely(() => write(d.params), d.detail);
}

/** An assumption in the active language; the server's English `text` when the app cannot. */
export function assumptionText(a: Assumption): string {
  const write = ASSUMPTION_TEXT.get(a.code);
  if (write === undefined || !complete(a.params, ASSUMPTION_PARAMS[a.code])) {
    return a.text;
  }
  return safely(() => write(a.params), a.text);
}
