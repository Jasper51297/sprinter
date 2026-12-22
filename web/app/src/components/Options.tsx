/** Result cards: a bet (aggressive option) and a baseline row. */
import type { Itinerary, SearchLookup, SearchView } from '@sprinter/contracts';
import type { Epoch } from '../engine/api.ts';
import {
  betChance,
  boardsAfterWhistle,
  decisiveTransfer,
  driverText,
  estimateLabel,
  itinerarySafetyFlags,
  riskText,
  safetyFlagText,
  slackBandText,
  transferLegs,
  tripLabel,
  whistleWarning,
} from '../domain/present.ts';
import { formatClock, formatDuration, formatSignedMinutes } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { RiskIcon, SlackIcon } from './Indicators.tsx';
import { href } from '../routes.ts';

/** 'departs in 7 min', 'departs now' (under a minute), 'departed'; minutes rounded down. */
export function departsText(departure: Epoch, now: Epoch): string {
  const left = departure - now;
  if (left < 0) {
    return t('results.departed');
  }
  if (left < 60) {
    return t('results.departsNow');
  }
  const minutes = Math.floor(left / 60);
  return t('results.departsIn', {
    time: minutes < 60 ? t('time.minutes', { n: minutes }) : formatDuration(minutes * 60),
  });
}

/** 'direct', '1 change', '2 changes'. */
export function changesText(n: number): string {
  return n === 0 ? t('results.direct') : t('results.changes', { count: n });
}

/** Whether a search is for leaving after a time or arriving by one (decision D24). */
export type TimeMode = SearchView['timeMode'];

/**
 * What missing the bet means. Leaving after: what it costs against the official option.
 * Arriving by: how late you arrive ("12 min late"), or that you are still on time.
 */
export function missText(it: Itinerary, mode: TimeMode = 'depart-after'): string {
  if (mode === 'arrive-by') {
    const late = it.bet?.lateIfMissedS ?? null;
    if (late === null) {
      return t('results.lateUnknown');
    }
    return late > 0
      ? t('results.lateIfMissed', { time: formatDuration(late) })
      : t('results.stillOnTime');
  }
  const cost = it.bet?.costIfMissedVsBaselineS ?? null;
  if (cost === null) {
    return t('results.costUnknown');
  }
  return t('results.missCost', { cost: formatSignedMinutes(Math.max(0, cost)) });
}

/**
 * The expected saving (chance-weighted). Arriving by, it is the later departure minus how late
 * you would arrive on average.
 */
export function expectedText(it: Itinerary, mode: TimeMode = 'depart-after'): string {
  const e = it.bet?.expectedSavingS ?? null;
  if (e === null) {
    return t('results.expectedUnknown');
  }
  if (mode === 'arrive-by') {
    return e >= 0
      ? t('results.expectedLater', { time: formatDuration(e) })
      : t('results.expectedWorse', { time: formatDuration(-e) });
  }
  return e >= 0
    ? t('results.expectedSaves', { time: formatDuration(e) })
    : t('results.expectedLoses', { time: formatDuration(-e) });
}

/**
 * The bet's headline. Leaving after: the time saved if you make it. Arriving by: how much later
 * you can leave, or, when no official option arrives in time, that plainly.
 */
export function gainText(it: Itinerary, mode: TimeMode = 'depart-after'): string {
  if (mode === 'arrive-by') {
    return it.bet !== null && it.bet.savingIfMadeS === null
      ? t('results.noOfficialInTime')
      : t('results.leaveLater', { time: formatDuration(it.savingS ?? 0) });
  }
  return t('results.savesIfMade', { time: formatDuration(it.savingS ?? 0) });
}

export function BetCard(props: {
  readonly it: Itinerary;
  readonly index: number;
  readonly lookup: SearchLookup;
  readonly now: Epoch;
  readonly mode?: TimeMode;
}) {
  const { it, index } = props;
  const mode = props.mode ?? 'depart-after';
  const decisive = decisiveTransfer(it);
  // The bet's own chance (decision M3), never the decisive change's alone.
  const chance = betChance(it);
  const unknown = chance !== null && chance.risk.pMake === null;
  const flags = itinerarySafetyFlags(it);
  const titleId = `bet-${index}-title`;
  return (
    <article className="card bet" aria-labelledby={titleId}>
      <a className="card-link" href={href({ name: 'itinerary', group: 'bet', index })}>
        <h4 id={titleId}>
          {formatClock(it.departure)} → {formatClock(it.arrival)}
          <span className="sub"> · {changesText(it.transfers)}</span>
        </h4>
        <p className="countdown">{departsText(it.departure, props.now)}</p>
        <p className="saving">{gainText(it, mode)}</p>
        {it.bet?.freeBet === true && (
          <p className="free-bet">
            {mode === 'arrive-by' ? t('results.freeBetArriveBy') : t('results.freeBetLine')}
          </p>
        )}
        <dl className="facts">
          <div>
            <dt>{t('results.slack')}</dt>
            <dd>
              <SlackIcon band={it.worstSlackBand} />
              {t('results.slackWithBand', {
                slack:
                  decisive === null ? '—' : t('time.seconds', { n: Math.round(decisive.slackS) }),
                band: slackBandText(it.worstSlackBand),
              })}
            </dd>
          </div>
          <div>
            <dt>{t('results.chance')}</dt>
            <dd className={chance === null || unknown ? 'unknown' : undefined}>
              {chance !== null && (
                <RiskIcon band={chance.risk.band} known={chance.risk.pMake !== null} />
              )}
              {chance === null ? '—' : riskText(chance.risk)}
            </dd>
          </div>
          <div>
            <dt>{t('results.ifMissed')}</dt>
            <dd>{missText(it, mode)}</dd>
          </div>
          <div>
            <dt>{t('results.expected')}</dt>
            <dd>{expectedText(it, mode)}</dd>
          </div>
        </dl>
        {unknown && chance.reasons.length > 0 && (
          <p className="chance-why" data-testid="chance-why">
            {t('results.chanceUnknownWhy', { reasons: chance.reasons.map(driverText).join('; ') })}
          </p>
        )}
        {flags.length > 0 && (
          <p className="flag-line">
            {t('results.warningFlags', { flags: flags.map(safetyFlagText).join(', ') })}
          </p>
        )}
        {transferLegs(it).some(boardsAfterWhistle) && (
          <p className="whistle-warning">{whistleWarning()}</p>
        )}
        <p className="estimate-label">{estimateLabel()}</p>
      </a>
    </article>
  );
}

export function BaselineRow(props: {
  readonly it: Itinerary;
  readonly index: number;
  readonly lookup: SearchLookup;
  readonly now: Epoch;
}) {
  const { it, index, lookup } = props;
  const trains = it.legs
    .filter((l) => l.kind === 'ride')
    .map((l) => tripLabel(lookup, l.tripIdx))
    .join(', ');
  return (
    <a className="baseline-row" href={href({ name: 'itinerary', group: 'base', index })}>
      <span className="times">
        {formatClock(it.departure)} → {formatClock(it.arrival)}
        <span className="countdown"> · {departsText(it.departure, props.now)}</span>
      </span>
      <span className="sub">
        {formatDuration(it.arrival - it.departure)} · {changesText(it.transfers)} · {trains}
      </span>
    </a>
  );
}
