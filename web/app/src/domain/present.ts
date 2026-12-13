/**
 * Plain-language labels for engine values. Kept in one place so every screen says the same
 * thing, and so tests can pin the honesty rules (e.g. unknown risk is never shown as a number).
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
import { learnedNote } from './calibration.ts';

/** Shown on every aggressive option (CLAUDE.md rule 8). */
export const ESTIMATE_LABEL = 'Sprinter estimate — not NS information';

/** Decision M11: shown wherever a plan only works by boarding after the whistle. */
export const WHISTLE_WARNING =
  "You'd board after the whistle: NS doesn't allow this and the doors may already be closing.";

/** A risk driver in plain words (the whistle warning always in the same wording). */
export function driverText(d: RiskDriver): string {
  return d.kind === 'boards-after-whistle' ? WHISTLE_WARNING : d.detail;
}

/** True when this transfer only works by boarding after the whistle. */
export function boardsAfterWhistle(t: TransferLeg): boolean {
  return t.risk.drivers.some((d) => d.kind === 'boards-after-whistle');
}

export const SLACK_BAND_LABEL: Readonly<Record<SlackBand, string>> = {
  0: '2 min or more',
  1: '1–2 min',
  2: '30–60 s',
  3: 'under 30 s',
};

export const RISK_BAND_LABEL: Readonly<Record<RiskBand, string>> = {
  high: 'high',
  medium: 'medium',
  low: 'low',
  unknown: 'unknown',
};

/** '86 % chance' or 'Chance unknown'. Never a number when pMake is null. */
export function riskText(risk: Pick<Risk, 'pMake' | 'band'>): string {
  if (risk.pMake === null || risk.band === 'unknown') {
    return 'Chance unknown';
  }
  return `${Math.round(risk.pMake * 100)} % chance (${RISK_BAND_LABEL[risk.band]})`;
}

export const SAFETY_FLAG_LABEL: Readonly<Record<SafetyFlag, string>> = {
  crowded: 'Often crowded',
  narrow_platform: 'Narrow platform',
  level_crossing: 'Pedestrian level crossing',
};

export const SEGMENT_LABEL: Readonly<Record<string, string>> = {
  platform: 'Platform',
  walk: 'Walk',
  stairs: 'Stairs',
  escalator: 'Escalator',
  lift: 'Lift',
  crossing: 'Crossing',
};

export const MODE_LABEL: Readonly<Record<Mode, string>> = {
  rail: 'Train',
  metro: 'Metro',
  tram: 'Tram',
  bus: 'Bus',
  ferry: 'Ferry',
};

/**
 * Rows of the time breakdown, in the order of docs/transfer-model.md. The learned correction's
 * note says what it rests on (`learned` of the estimate; a search saved by an earlier app version
 * has none).
 */
export function breakdownRows(
  b: TransferBreakdown,
  learned?: LearnedCorrection | null,
): readonly { key: keyof TransferBreakdown; label: string; seconds: Seconds; note?: string }[] {
  return [
    { key: 'alight', label: 'Getting off the train', seconds: b.alight },
    { key: 'onPlatform', label: 'Along the platforms (best door)', seconds: b.onPlatform },
    { key: 'horizontal', label: 'Walking/running', seconds: b.horizontal },
    { key: 'vertical', label: 'Stairs, escalators, lifts', seconds: b.vertical },
    { key: 'gates', label: 'Ticket gates (train ↔ metro)', seconds: b.gates },
    {
      key: 'doorLead',
      label: 'Doors close before departure',
      seconds: b.doorLead,
      note:
        b.doorLead === 0
          ? 'not counted: this profile does not respect the whistle'
          : 'operator rule, never reduced',
    },
    { key: 'reserve', label: 'Your reserve', seconds: b.reserve },
    {
      key: 'calibration',
      label: 'Learned correction',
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
  const tight = transferLegs(it).filter((t) => t.tight);
  return tight.reduce<TransferLeg | null>(
    (worst, t) => (worst === null || t.slackS < worst.slackS ? t : worst),
    null,
  );
}

export function stationName(lookup: SearchLookup, complexIdx: number): string {
  return lookup.complexes[complexIdx]?.name ?? 'Unknown station';
}

/** 'platform 5a', 'metro', or 'platform ?' when unknown. */
export function platformLabel(lookup: SearchLookup, platformIdx: number | null): string {
  if (platformIdx === null) {
    return 'platform ?';
  }
  const p = lookup.platforms[platformIdx];
  if (p === undefined) {
    return 'platform ?';
  }
  if (p.code === null) {
    return p.mode === 'metro' ? 'metro platform' : 'platform ?';
  }
  return `platform ${p.code}`;
}

/** 'IC 2811' style label for a trip. */
export function tripLabel(lookup: SearchLookup, tripIdx: number): string {
  const t = lookup.trips[tripIdx];
  if (t === undefined) {
    return 'Unknown train';
  }
  const product = t.product ?? MODE_LABEL[t.mode];
  return t.trainNumber === null ? product : `${product} ${t.trainNumber}`;
}

/** Union of the safety flags on an itinerary's transfers. */
export function itinerarySafetyFlags(it: Itinerary): SafetyFlag[] {
  const flags = new Set<SafetyFlag>();
  for (const t of transferLegs(it)) {
    t.needed.safetyFlags.forEach((f) => flags.add(f));
  }
  return [...flags];
}

/** m/s → km/h with one decimal. */
export function kmh(mps: number): string {
  return `${(mps * 3.6).toFixed(1)} km/h`;
}
