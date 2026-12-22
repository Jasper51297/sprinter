/**
 * Plain-language labels for engine values, in the active language (`i18n`, keys `results.*`).
 * Kept in one place so every screen says the same thing, and so tests can pin the honesty rules
 * (e.g. unknown risk is never shown as a number). Each label is written when it is asked for, so
 * it follows a change of language.
 */
import type {
  Itinerary,
  LearnedCorrection,
  Mode,
  Risk,
  RiskDriver,
  SafetyFlag,
  SearchLookup,
  TransferBreakdown,
  TransferLeg,
} from '@sprinter/contracts';
import type { RiskBand, Seconds, SlackBand } from '../engine/api.ts';
import { formatFixed, t, type Key } from '../i18n/index.ts';
import { learnedNote } from './calibration.ts';
import { riskDriverText } from './explain.ts';

/** Shown on every aggressive option (CLAUDE.md rule 8). */
export function estimateLabel(): string {
  return t('results.estimateLabel');
}

/** Decision M11: shown wherever a plan only works by boarding after the whistle. */
export function whistleWarning(): string {
  return t('results.whistleWarning');
}

/**
 * A risk driver in plain words, in the active language (`explain.ts`). Boarding after the
 * whistle always reads as the whistle warning, the same sentence everywhere (CLAUDE.md rule 7).
 */
export function driverText(d: RiskDriver): string {
  return d.kind === 'boards-after-whistle' ? whistleWarning() : riskDriverText(d);
}

/** True when this transfer only works by boarding after the whistle. */
export function boardsAfterWhistle(leg: TransferLeg): boolean {
  return leg.risk.drivers.some((d) => d.kind === 'boards-after-whistle');
}

const SLACK_BAND_KEY = {
  0: 'results.slackBand.0',
  1: 'results.slackBand.1',
  2: 'results.slackBand.2',
  3: 'results.slackBand.3',
  4: 'results.slackBand.4',
} as const satisfies Record<SlackBand, Key>;

/** '2 min or more', '1–2 min', '30–60 s', 'under 30 s', 'does not fit'. */
export function slackBandText(band: SlackBand): string {
  return t(SLACK_BAND_KEY[band]);
}

const RISK_BAND_KEY = {
  high: 'results.riskBand.high',
  medium: 'results.riskBand.medium',
  low: 'results.riskBand.low',
  unknown: 'results.riskBand.unknown',
} as const satisfies Record<RiskBand, Key>;

/** '86 % chance (low)' or 'Chance unknown'. Never a number when pMake is null. */
export function riskText(risk: Pick<Risk, 'pMake' | 'band'>): string {
  if (risk.pMake === null || risk.band === 'unknown') {
    return t('results.chanceUnknown');
  }
  return t('results.chancePercent', {
    percent: Math.round(risk.pMake * 100),
    band: t(RISK_BAND_KEY[risk.band]),
  });
}

const SAFETY_FLAG_KEY = {
  crowded: 'results.flag.crowded',
  narrow_platform: 'results.flag.narrowPlatform',
  level_crossing: 'results.flag.levelCrossing',
  tram_tracks: 'results.flag.tramTracks',
} as const satisfies Record<SafetyFlag, Key>;

/** 'Often crowded', 'Narrow platform', 'Level crossing over train tracks', 'Crosses tram tracks'. */
export function safetyFlagText(flag: SafetyFlag): string {
  return t(SAFETY_FLAG_KEY[flag]);
}

const SEGMENT_KEY = {
  platform: 'results.segment.platform',
  walk: 'results.segment.walk',
  stairs: 'results.segment.stairs',
  escalator: 'results.segment.escalator',
  lift: 'results.segment.lift',
  crossing: 'results.segment.crossing',
} as const satisfies Record<string, Key>;

/** A path segment's kind in words; a kind the app does not know is shown as it is. */
export function segmentText(kind: string): string {
  return Object.prototype.hasOwnProperty.call(SEGMENT_KEY, kind)
    ? t(SEGMENT_KEY[kind as keyof typeof SEGMENT_KEY])
    : kind;
}

const MODE_KEY = {
  rail: 'results.mode.rail',
  metro: 'results.mode.metro',
  tram: 'results.mode.tram',
  bus: 'results.mode.bus',
  ferry: 'results.mode.ferry',
} as const satisfies Record<Mode, Key>;

/** 'Train', 'Metro', 'Tram', 'Bus', 'Ferry'. */
export function modeText(mode: Mode): string {
  return t(MODE_KEY[mode]);
}

/** The modes in words, each written in the active language when it is read. */
export const MODE_LABEL: Readonly<Record<Mode, string>> = {
  get rail() {
    return modeText('rail');
  },
  get metro() {
    return modeText('metro');
  },
  get tram() {
    return modeText('tram');
  },
  get bus() {
    return modeText('bus');
  },
  get ferry() {
    return modeText('ferry');
  },
};

/** The order in which modes are named and listed. */
export const MODE_ORDER: readonly Mode[] = ['rail', 'metro', 'tram', 'bus', 'ferry'];

/**
 * The modes of a station or stop in words, in a fixed order: 'Tram · Bus'. A mode the app has
 * no word for is left out; '' when none is left.
 */
export function modesText(modes: readonly string[]): string {
  return MODE_ORDER.filter((m) => modes.includes(m))
    .map((m) => modeText(m))
    .join(' · ');
}

/**
 * Rows of the time breakdown, in the order of docs/transfer-model.md. The learned correction's
 * note says what it rests on (`learned` of the estimate; a search saved by an earlier app version
 * has none); the walk along the platforms says where it starts (`alongPlatforms`: the best door,
 * or the coach of the advice).
 */
export function breakdownRows(
  b: TransferBreakdown,
  learned?: LearnedCorrection | null,
  alongPlatforms: string = t('results.row.onPlatformBestDoor'),
): readonly { key: keyof TransferBreakdown; label: string; seconds: Seconds; note?: string }[] {
  return [
    { key: 'alight', label: t('results.row.alight'), seconds: b.alight },
    {
      key: 'onPlatform',
      label: t('results.row.onPlatform'),
      seconds: b.onPlatform,
      note: alongPlatforms,
    },
    { key: 'horizontal', label: t('results.row.horizontal'), seconds: b.horizontal },
    { key: 'vertical', label: t('results.row.vertical'), seconds: b.vertical },
    { key: 'gates', label: t('results.row.gates'), seconds: b.gates },
    {
      key: 'doorLead',
      label: t('results.row.doorLead'),
      seconds: b.doorLead,
      note: b.doorLead === 0 ? t('results.row.doorLeadOff') : t('results.row.doorLeadOn'),
    },
    { key: 'reserve', label: t('results.row.reserve'), seconds: b.reserve },
    {
      key: 'calibration',
      label: t('results.row.calibration'),
      seconds: b.calibration,
      note: learnedNote(learned),
    },
  ];
}

export function transferLegs(it: Itinerary): TransferLeg[] {
  return it.legs.filter((l): l is TransferLeg => l.kind === 'transfer');
}

/** The tight transfer with the least slack (the one that decides the bet). */
export function decisiveTransfer(it: Itinerary): TransferLeg | null {
  const tight = transferLegs(it).filter((leg) => leg.tight);
  return tight.reduce<TransferLeg | null>(
    (worst, leg) => (worst === null || leg.slackS < worst.slackS ? leg : worst),
    null,
  );
}

/** A chance's band as the server bands one (docs/risk-model.md): high from 90 %, medium from
 * 70 %, otherwise low. */
export function chanceBand(pMake: number): Exclude<RiskBand, 'unknown'> {
  return pMake >= 0.9 ? 'high' : pMake >= 0.7 ? 'medium' : 'low';
}

/** Whether a change counts in its bet (decision M3): it is tight, or only an official rule
 * allows it. */
export function inBet(leg: TransferLeg): boolean {
  return leg.tight || leg.risk.drivers.some((d) => d.kind === 'official-only');
}

/** Drivers the search adds beside a chance without making it unknown. */
const BESIDE_CHANCE: ReadonlySet<string> = new Set(['boards-after-whistle', 'estimate-short']);

/**
 * Why a change's chance is unknown: its first driver apart from those the search adds beside a
 * chance (boarding after the whistle, an estimate longer than the time available). The server
 * lists the reasons a chance is unknown before its other drivers. Null when the chance is known.
 */
export function unknownReason(leg: TransferLeg): RiskDriver | null {
  if (leg.risk.pMake !== null) {
    return null;
  }
  return leg.risk.drivers.find((d) => !BESIDE_CHANCE.has(d.kind)) ?? null;
}

/** A bet's chance as a bet card shows it: the chance with its band, and why it is unknown. */
export interface BetChance {
  readonly risk: Pick<Risk, 'pMake' | 'band'>;
  /** The reasons of the bet's changes whose chance is unknown (`unknownReason`), each once. */
  readonly reasons: readonly RiskDriver[];
}

/**
 * The chance of making a bet (decision M3): the server's `bet.pMake`, the product of the chances
 * of the changes the bet depends on (`inBet`); without a bet (no official option to compare
 * with), the same product. Unknown, never a number, when any of those changes has an unknown
 * chance. Null when no change is in the bet.
 */
export function betChance(it: Itinerary): BetChance | null {
  const legs = transferLegs(it).filter(inBet);
  if (legs.length === 0) {
    return null;
  }
  const reasons: RiskDriver[] = [];
  for (const leg of legs) {
    const reason = unknownReason(leg);
    if (reason !== null && !reasons.some((r) => driverText(r) === driverText(reason))) {
      reasons.push(reason);
    }
  }
  const product = legs.every((leg) => leg.risk.pMake !== null)
    ? legs.reduce((p, leg) => p * (leg.risk.pMake ?? 1), 1)
    : null;
  const pMake = it.bet === null ? product : it.bet.pMake;
  return {
    risk: pMake === null ? { pMake: null, band: 'unknown' } : { pMake, band: chanceBand(pMake) },
    reasons,
  };
}

export function stationName(lookup: SearchLookup, complexIdx: number): string {
  return lookup.complexes[complexIdx]?.name ?? t('results.unknownStation');
}

/** A station id plain enough to show when nothing names the station: letters, digits and
 * `: . _ -`, at most 100 characters, as the timetable's stop-area ids are. */
const PLAIN_ID = /^[A-Za-z0-9:._-]{1,100}$/;

/** A station's id as text when nothing names it: the id itself when it is plain (`PLAIN_ID`),
 * else "Unknown station". */
export function stationIdText(id: string): string {
  return PLAIN_ID.test(id) ? id : t('results.unknownStation');
}

/**
 * 'platform 5a', 'metro platform', 'stop A' or 'tram stop' (a tram stop with or without its
 * code), 'stop B' or 'bus stop' (a bus stop with or without its code), or 'platform ?' when
 * unknown. `vehicle` is the mode of the ride that uses the stop, when known: a stop served by
 * both tram and bus is a tram stop in the timetable, and reads as a bus stop for a bus.
 */
export function platformLabel(
  lookup: SearchLookup,
  platformIdx: number | null,
  vehicle?: Mode,
): string {
  if (platformIdx === null) {
    return t('results.platformUnknown');
  }
  const p = lookup.platforms[platformIdx];
  if (p === undefined) {
    return t('results.platformUnknown');
  }
  if (p.mode === 'bus' || (p.mode === 'tram' && vehicle === 'bus')) {
    return p.code === null ? t('results.busStop') : t('results.busStopCode', { code: p.code });
  }
  if (p.mode === 'tram') {
    return p.code === null ? t('results.tramStop') : t('results.tramStopCode', { code: p.code });
  }
  if (p.code === null) {
    return p.mode === 'metro' ? t('results.metroPlatform') : t('results.platformUnknown');
  }
  return t('results.platform', { code: p.code });
}

/** The mode of a ride, when the lookup knows the trip. */
export function tripMode(lookup: SearchLookup, tripIdx: number): Mode | undefined {
  return lookup.trips[tripIdx]?.mode;
}

/** A trip's line (decision D33: the server gives a train's only when it holds a digit); null
 * without one, and for a search saved by an earlier app version, which has none. */
function lineOf(trip: { readonly line?: unknown }): string | null {
  const line = trip.line;
  return typeof line === 'string' && line !== '' ? line : null;
}

/**
 * A trip's short label, as lists, live mode and logged outcomes show it (decision D33): a metro,
 * tram or bus by its line ('Metro A', 'Tram 9', 'Bus 12'; the mode alone without one); a train
 * by its line and number when the timetable gives a line ('IC37 3718'), else by its product and
 * number ('Intercity 2811').
 */
export function tripLabel(lookup: SearchLookup, tripIdx: number): string {
  const trip = lookup.trips[tripIdx];
  if (trip === undefined) {
    return t('results.unknownTrain');
  }
  const line = lineOf(trip);
  if (trip.mode !== 'rail') {
    return line === null
      ? modeText(trip.mode)
      : t('results.modeLine', { mode: modeText(trip.mode), line });
  }
  if (line !== null) {
    return trip.trainNumber === null
      ? line
      : t('results.trainLine', { line, number: trip.trainNumber });
  }
  const product = trip.product ?? modeText(trip.mode);
  return trip.trainNumber === null ? product : `${product} ${trip.trainNumber}`;
}

/**
 * A ride's label as a journey's legs show it: where it is going after its label ('Tram 9 →
 * Scheveningen Noord', 'Bus 12 → Zeist Busstation'; at a stop, the line and direction tell
 * rides apart), and a train with a line by its product, line and number ('Intercity IC37 3718 →
 * Enkhuizen'). No arrow without a headsign.
 */
export function rideLabel(lookup: SearchLookup, tripIdx: number): string {
  const trip = lookup.trips[tripIdx];
  if (trip === undefined) {
    return t('results.unknownTrain');
  }
  const line = lineOf(trip);
  const label =
    trip.mode === 'rail' && line !== null && trip.trainNumber !== null
      ? t('results.trainLineProduct', {
          product: trip.product ?? modeText('rail'),
          line,
          number: trip.trainNumber,
        })
      : tripLabel(lookup, tripIdx);
  return trip.headsign !== null && trip.headsign !== ''
    ? t('results.rideToward', { ride: label, headsign: trip.headsign })
    : label;
}

/** Union of the safety flags on an itinerary's transfers. */
export function itinerarySafetyFlags(it: Itinerary): SafetyFlag[] {
  const flags = new Set<SafetyFlag>();
  for (const leg of transferLegs(it)) {
    leg.needed.safetyFlags.forEach((f) => flags.add(f));
  }
  return [...flags];
}

/** m/s → km/h with one decimal ('11.5 km/h', '11,5 km/u'). */
export function kmh(mps: number): string {
  return t('results.kmh', { n: formatFixed(mps * 3.6, 1) });
}
