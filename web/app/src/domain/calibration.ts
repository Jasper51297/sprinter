/**
 * What the server learned from your outcomes, in plain words in the active language (History,
 * Settings, transfer detail). The numbers come from `GET /api/calibration` and from a personal
 * estimate's `learned`; nothing is computed here beyond rounding and wording.
 *
 * "Compared with the model" is the server's median of (your time on your feet − the model's time
 * for the same), over the outcomes where you noted seconds: negative means you were faster.
 */
import type {
  CalibrationView,
  LearnedCorrection,
  PairCorrection,
  PlatformName,
  SpeedFactor,
  StationSummary,
} from '@sprinter/contracts';
import { formatNumber, t, type Key } from '../i18n/index.ts';
import { profileName } from './profiles.ts';

/** Within this many seconds of the model counts as "about the same". */
export const EVEN_S = 3;

/** The time-of-day buckets, as said after "on" ('weekday peak'; Dutch 'de spits op werkdagen'). */
const BUCKET_KEY = {
  'weekday-peak': 'history.bucket.weekdayPeak',
  'weekday-offpeak': 'history.bucket.weekdayOffpeak',
  weekend: 'history.bucket.weekend',
} as const satisfies Record<PairCorrection['bucket'], Key>;

/** A count with an explicit sign: '+8', '−5', '0'. */
function signed(s: number): string {
  return s > 0 ? `+${formatNumber(s)}` : s < 0 ? `−${formatNumber(-s)}` : '0';
}

/** A factor as the server reports it, to two decimals: '0.93' ('0,93' in Dutch). */
function factorText(factor: number): string {
  return formatNumber(Math.round(factor * 100) / 100);
}

/**
 * An age-weighted count of outcomes, as the server reports it: one decimal below 10, whole
 * numbers from there.
 */
export function outcomesText(n: number): string {
  const value = n < 10 ? Math.round(n * 10) / 10 : Math.round(n);
  return t('history.outcomes', { count: value });
}

/** '×0.92 (8 % faster than the model)', '×1 (as the model)'. */
export function speedText(factor: number): string {
  const percent = Math.round(Math.abs(1 - factor) * 100);
  if (percent === 0) {
    return t('history.speed.asModel', { factor: factorText(factor) });
  }
  return t(factor < 1 ? 'history.speed.faster' : 'history.speed.slower', {
    factor: factorText(factor),
    percent,
  });
}

/** 'Running: ×0.92 (8 % faster than the model), from 12 outcomes'. */
export function speedLine(s: SpeedFactor): string {
  const who = s.profileId === null ? t('history.speed.shared') : profileName(s.profileId);
  return t('history.speed.line', {
    who,
    speed: speedText(s.factor),
    outcomes: outcomesText(s.effectiveOutcomes),
  });
}

export type Verdict = 'beat' | 'even' | 'behind' | 'unknown';

/** Where you stand against the model: from the median, when seconds were noted. */
export function verdictOf(medianVsModelS: number | null): Verdict {
  if (medianVsModelS === null) {
    return 'unknown';
  }
  if (medianVsModelS <= -EVEN_S) {
    return 'beat';
  }
  return medianVsModelS >= EVEN_S ? 'behind' : 'even';
}

/** '8 s faster than the model', '12 s slower than the model', 'about as fast as the model'. */
export function versusText(medianVsModelS: number | null, timed: number): string {
  if (medianVsModelS === null) {
    return t('history.versus.none');
  }
  const s = Math.round(Math.abs(medianVsModelS));
  switch (verdictOf(medianVsModelS)) {
    case 'beat':
      return t('history.versus.faster', { s, timed });
    case 'behind':
      return t('history.versus.slower', { s, timed });
    default:
      return t('history.versus.even', { timed });
  }
}

/** '5 outcomes: 3 room to spare, 1 just made it, 1 missed'. */
export function tallyText(
  tally: Pick<StationSummary, 'outcomes' | 'room' | 'just' | 'missed'>,
): string {
  return t('history.tally', {
    count: tally.outcomes,
    room: tally.room,
    just: tally.just,
    missed: tally.missed,
  });
}

/** '−6 s on weekday peak (from 4 outcomes)'. */
export function correctionText(c: PairCorrection): string {
  return t('history.correction', {
    signed: signed(Math.round(c.correctionS)),
    bucket: t(BUCKET_KEY[c.bucket]),
    outcomes: outcomesText(c.effectiveOutcomes),
  });
}

/**
 * 'platform 5a', 'metro platform', 'stop A' or 'tram stop', 'stop B' or 'bus stop', or
 * 'platform ?' (with the id) when unknown.
 */
export function platformNameText(p: PlatformName): string {
  if (p.mode === null) {
    return t('history.platform.gone', { id: p.id });
  }
  if (p.mode === 'bus') {
    return p.code === null
      ? t('history.platform.bus')
      : t('history.platform.busCode', { code: p.code });
  }
  if (p.mode === 'tram') {
    return p.code === null
      ? t('history.platform.tram')
      : t('history.platform.tramCode', { code: p.code });
  }
  if (p.code === null) {
    return p.mode === 'metro' ? t('history.platform.metro') : t('history.platform.unknown');
  }
  return t('history.platform.code', { code: p.code });
}

/**
 * The note on the breakdown's "Learned correction" row: what it rests on, or that nothing was
 * learned for this transfer.
 */
export function learnedNote(learned: LearnedCorrection | null | undefined): string {
  if (learned === null || learned === undefined) {
    return t('history.learned.none');
  }
  const parts = [
    t('history.learned.speed', {
      factor: factorText(learned.speedFactor),
      outcomes: outcomesText(learned.speedOutcomes),
    }),
  ];
  if (learned.pairOutcomes > 0) {
    parts.push(
      t('history.learned.pair', {
        signed: signed(Math.round(learned.pairCorrectionS)),
        outcomes: outcomesText(learned.pairOutcomes),
      }),
    );
  }
  return t('history.learned.note', { parts: parts.join('; ') });
}

type LeftOut = CalibrationView['leftOut'][number];

const LEFT_OUT_KEY = {
  'before-reset': 'history.leftOut.beforeReset',
  'no-profile-estimate': 'history.leftOut.noProfileEstimate',
  'no-estimate-for-new-platform': 'history.leftOut.noEstimateForNewPlatform',
  'platform-unknown': 'history.leftOut.platformUnknown',
  implausible: 'history.leftOut.implausible',
} as const satisfies Record<LeftOut['reason'], Key>;

/** 'Not used for learning: 3 outcomes logged without your profile's estimate.' */
export function leftOutText(l: LeftOut): string {
  return t(LEFT_OUT_KEY[l.reason], { count: l.outcomes });
}

/** Said whenever what was fitted failed its checks. */
export function refusedText(): string {
  return t('history.refused');
}
