/** Result cards: a bet (aggressive option) and a baseline row. */
import type { Itinerary } from '@sprinter/engine';
import type { SearchLookup } from '../engine/api.ts';
import {
  boardsAfterWhistle,
  decisiveTransfer,
  ESTIMATE_LABEL,
  itinerarySafetyFlags,
  riskText,
  SAFETY_FLAG_LABEL,
  SLACK_BAND_LABEL,
  transferLegs,
  tripLabel,
  WHISTLE_WARNING,
} from '../domain/present.ts';
import { formatClock, formatDuration, formatSignedMinutes } from '../domain/time.ts';
import { href } from '../routes.ts';

function changes(n: number): string {
  return n === 0 ? 'direct' : n === 1 ? '1 change' : `${n} changes`;
}

export function missText(it: Itinerary): string {
  const cost = it.bet?.costIfMissedVsBaselineS ?? null;
  if (cost === null) {
    return 'Cost unknown';
  }
  return `${formatSignedMinutes(Math.max(0, cost))} vs official option`;
}

export function expectedText(it: Itinerary): string {
  const e = it.bet?.expectedSavingS ?? null;
  if (e === null) {
    return 'Unknown (chance unknown)';
  }
  return e >= 0
    ? `Saves ${formatDuration(e)} on average`
    : `Loses ${formatDuration(-e)} on average`;
}

export function BetCard(props: {
  readonly it: Itinerary;
  readonly index: number;
  readonly lookup: SearchLookup;
}) {
  const { it, index } = props;
  const t = decisiveTransfer(it);
  const flags = itinerarySafetyFlags(it);
  const titleId = `bet-${index}-title`;
  return (
    <article className="card bet" aria-labelledby={titleId}>
      <a className="card-link" href={href({ name: 'itinerary', group: 'bet', index })}>
        <h4 id={titleId}>
          {formatClock(it.departure)} → {formatClock(it.arrival)}
          <span className="sub"> · {changes(it.transfers)}</span>
        </h4>
        <p className="saving">Saves {formatDuration(it.savingS ?? 0)} if you make it</p>
        {it.bet?.freeBet === true && (
          <p className="free-bet">Free bet: missing it costs nothing vs the official option</p>
        )}
        <dl className="facts">
          <div>
            <dt>Slack</dt>
            <dd>
              {t === null ? '—' : `${Math.round(t.slackS)} s`} (
              {SLACK_BAND_LABEL[it.worstSlackBand]})
            </dd>
          </div>
          <div>
            <dt>Chance</dt>
            <dd className={t?.risk.pMake == null ? 'unknown' : undefined}>
              {t === null ? '—' : riskText(t.risk)}
            </dd>
          </div>
          <div>
            <dt>If missed</dt>
            <dd>{missText(it)}</dd>
          </div>
          <div>
            <dt>Expected</dt>
            <dd>{expectedText(it)}</dd>
          </div>
        </dl>
        {flags.length > 0 && (
          <p className="flag-line">Warning: {flags.map((f) => SAFETY_FLAG_LABEL[f]).join(', ')}</p>
        )}
        {transferLegs(it).some(boardsAfterWhistle) && (
          <p className="whistle-warning">{WHISTLE_WARNING}</p>
        )}
        <p className="estimate-label">{ESTIMATE_LABEL}</p>
      </a>
    </article>
  );
}

export function BaselineRow(props: {
  readonly it: Itinerary;
  readonly index: number;
  readonly lookup: SearchLookup;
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
      </span>
      <span className="sub">
        {formatDuration(it.arrival - it.departure)} · {changes(it.transfers)} · {trains}
      </span>
    </a>
  );
}
