/**
 * What the server learned from your outcomes, in plain words (History, Settings, transfer
 * detail). The numbers come from `GET /api/calibration` and from a personal estimate's
 * `learned`; nothing is computed here beyond rounding and wording.
 *
 * "Compared with the model" is the server's median of (your time on your feet − the model's time
 * for the same), over the outcomes where you noted seconds: negative means you were faster.
 */
import type {
  CalibrationView,
  LearnedCorrection,
  PairCorrection,
  PlatformName,
  ProfileId,
  SpeedFactor,
  StationSummary,
} from '@sprinter/contracts';

/** Within this many seconds of the model counts as "about the same". */
export const EVEN_S = 3;

export const BUCKET_LABEL: Readonly<Record<PairCorrection['bucket'], string>> = {
  'weekday-peak': 'weekday peak',
  'weekday-offpeak': 'weekday off-peak',
  weekend: 'weekend',
};

export const PROFILE_LABEL: Readonly<Record<ProfileId, string>> = {
  relaxed: 'Relaxed',
  brisk: 'Brisk',
  running: 'Running',
  sprint: 'Sprint',
};

/**
 * An age-weighted count of outcomes, as the server reports it: one decimal below 10, whole
 * numbers from there.
 */
export function outcomesText(n: number): string {
  const value = n < 10 ? Math.round(n * 10) / 10 : Math.round(n);
  return `${value} ${value === 1 ? 'outcome' : 'outcomes'}`;
}

/** '×0.92 (8 % faster than the model)', '×1 (as the model)'. */
export function speedText(factor: number): string {
  const shown = Math.round(factor * 100) / 100;
  const percent = Math.round(Math.abs(1 - factor) * 100);
  if (percent === 0) {
    return `×${shown} (as the model)`;
  }
  return `×${shown} (${percent} % ${factor < 1 ? 'faster' : 'slower'} than the model)`;
}

/** 'Running ×0.92 (8 % faster than the model), from 12 outcomes'. */
export function speedLine(s: SpeedFactor): string {
  const who = s.profileId === null ? 'Shared factor' : PROFILE_LABEL[s.profileId];
  return `${who}: ${speedText(s.factor)}, from ${outcomesText(s.effectiveOutcomes)}`;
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
    return 'no seconds noted, so no comparison with the model';
  }
  const s = Math.round(Math.abs(medianVsModelS));
  const basis = `median of ${timed} with seconds noted`;
  switch (verdictOf(medianVsModelS)) {
    case 'beat':
      return `${s} s faster than the model (${basis})`;
    case 'behind':
      return `${s} s slower than the model (${basis})`;
    default:
      return `about as fast as the model (${basis})`;
  }
}

/** '5 outcomes: 3 room to spare, 1 just made it, 1 missed'. */
export function tallyText(
  t: Pick<StationSummary, 'outcomes' | 'room' | 'just' | 'missed'>,
): string {
  return (
    `${t.outcomes} ${t.outcomes === 1 ? 'outcome' : 'outcomes'}: ${t.room} room to spare, ` +
    `${t.just} just made it, ${t.missed} missed`
  );
}

/** '−6 s on weekday peak (from 4 outcomes)'. */
export function correctionText(c: PairCorrection): string {
  const s = Math.round(c.correctionS);
  const signed = s > 0 ? `+${s}` : s < 0 ? `−${-s}` : '0';
  return `${signed} s on ${BUCKET_LABEL[c.bucket]} (from ${outcomesText(c.effectiveOutcomes)})`;
}

/** 'platform 5a', 'metro platform', or 'platform ?' (with the id) when unknown. */
export function platformNameText(p: PlatformName): string {
  if (p.mode === null) {
    return `platform ? (${p.id})`;
  }
  if (p.code === null) {
    return p.mode === 'metro' ? 'metro platform' : 'platform ?';
  }
  return `platform ${p.code}`;
}

/**
 * The note on the breakdown's "Learned correction" row: what it rests on, or that nothing was
 * learned for this transfer.
 */
export function learnedNote(learned: LearnedCorrection | null | undefined): string {
  if (learned === null || learned === undefined) {
    return 'none for this transfer';
  }
  const parts = [
    `speed ×${Math.round(learned.speedFactor * 100) / 100} from ${outcomesText(learned.speedOutcomes)}`,
  ];
  if (learned.pairOutcomes > 0) {
    const s = Math.round(learned.pairCorrectionS);
    parts.push(
      `this pair ${s > 0 ? `+${s}` : s < 0 ? `−${-s}` : '0'} s from ${outcomesText(learned.pairOutcomes)}`,
    );
  }
  return `learned from your outcomes: ${parts.join('; ')}`;
}

type LeftOut = CalibrationView['leftOut'][number];

const LEFT_OUT: Readonly<Record<LeftOut['reason'], string>> = {
  'before-reset': 'logged before the reset',
  'no-profile-estimate': "logged without your profile's estimate",
  'no-estimate-for-new-platform':
    'where the train moved to another platform and no estimate for the new one was recorded',
  'platform-unknown': 'where live data named a platform the current timetable does not know',
  implausible: 'that would mean a walk under 0 s or over 10 minutes',
};

/** 'Not used for learning: 3 outcomes logged without your profile's estimate.' */
export function leftOutText(l: LeftOut): string {
  return `Not used for learning: ${l.outcomes} ${l.outcomes === 1 ? 'outcome' : 'outcomes'} ${LEFT_OUT[l.reason]}.`;
}

/** Said whenever what was fitted failed its checks. */
export const REFUSED_TEXT =
  'What was learned did not pass its checks, so searches use the model as it is.';
