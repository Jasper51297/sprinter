/**
 * One option, leg by leg: rides and changes, with links to transfer detail and live mode. It
 * counts down to the departure and refreshes by itself like the results; after a refresh the
 * same option stays on screen. On opening it asks the server once which coach to ride in
 * (decision D30): each change then shows its coach ("coach 3/8"), and a bet shows the chance
 * and the bet the server worked out from the trains' positions, saying so.
 */
import type { CoachAdvice, Itinerary, SearchLookup } from '@sprinter/contracts';
import { departsText, expectedText, gainText, missText } from '../components/Options.tsx';
import { RefreshStatus } from '../components/RefreshStatus.tsx';
import { useAutoRefresh, useTicker } from '../live/auto-refresh.ts';
import {
  boardsAfterWhistle,
  decisiveTransfer,
  estimateLabel,
  platformLabel,
  rideLabel,
  riskText,
  stationName,
  tripMode,
  whistleWarning,
} from '../domain/present.ts';
import { formatClock, formatDuration } from '../domain/time.ts';
import { RiskIcon, SlackIcon, slackBandOf } from '../components/Indicators.tsx';
import { t } from '../i18n/index.ts';
import { coachShortText } from '../domain/coach.ts';
import { adviceFor, shownItinerary, useCoach } from '../live/coach.ts';
import { href, type Group } from '../routes.ts';
import { pickOption, useApp } from '../state.tsx';

function stationOfPlatform(lookup: SearchLookup, platformIdx: number): string {
  const p = lookup.platforms[platformIdx];
  return p === undefined ? t('results.unknownStation') : stationName(lookup, p.complexIdx);
}

/** 'coach 3/8' next to a change, when the server said which coach to ride in. */
function CoachTag(props: { readonly advice: CoachAdvice | null }) {
  return props.advice === null ? null : (
    <span className="tag coach-tag">{coachShortText(props.advice)}</span>
  );
}

export function NotFound() {
  return (
    <section className="screen" aria-labelledby="nf-title">
      <h2 id="nf-title">{t('results.notAvailable')}</h2>
      <p>{t('results.notInSearch')}</p>
      <a className="button primary" href={href({ name: 'search' })}>
        {t('results.planJourney')}
      </a>
    </section>
  );
}

export function ItineraryScreen(props: { readonly group: Group; readonly index: number }) {
  const app = useApp();
  useTicker(5000);
  const now = app.now();
  // The option with the answer it came from (decision M20): its lookup, time mode and search.
  const option = pickOption(app, props.group, props.index);
  const picked: Itinerary | null = option?.it ?? null;
  const view = option?.view ?? null;
  const coach = useCoach(app.engine, view, picked, app.now);
  const it = picked === null ? null : shownItinerary(picked, coach);
  // Refreshes by itself while this option departs ahead; it stays selected afterwards.
  const auto = useAutoRefresh({
    refresh: app.refreshSearch,
    now: app.now,
    answeredAt: app.searchAt,
    stopped: app.autoRefreshStopped,
    ahead: it !== null && it.departure > now,
  });
  if (it === null || view === null) {
    return <NotFound />;
  }
  const { lookup } = view;
  const mode = view.timeMode;
  const decisive = decisiveTransfer(it);
  const decisiveIdx = decisive === null ? -1 : it.legs.indexOf(decisive);
  return (
    <section className="screen itinerary-screen" aria-labelledby="it-title">
      <h2 id="it-title">
        {formatClock(it.departure)} → {formatClock(it.arrival)}
      </h2>
      <p className="sub">
        {formatDuration(it.arrival - it.departure)} ·{' '}
        {it.kind === 'aggressive' ? t('results.kindBet') : t('results.kindBaseline')}
      </p>
      <p className="countdown">{departsText(it.departure, now)}</p>
      <RefreshStatus auto={auto} answeredAt={app.searchAt} now={now} />
      {it.kind === 'aggressive' && (
        <>
          <p className="estimate-label">{estimateLabel()}</p>
          {it !== picked && (
            <p className="coach-updated" data-testid="coach-updated">
              {t('results.coach.updated')}
            </p>
          )}
          <dl className="facts">
            <div>
              <dt>
                {mode === 'arrive-by'
                  ? t('results.leaveLaterLabel')
                  : t('results.savesIfMadeLabel')}
              </dt>
              <dd>{mode === 'arrive-by' ? gainText(it, mode) : formatDuration(it.savingS ?? 0)}</dd>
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
          {it.bet?.freeBet === true && (
            <p className="free-bet">
              {mode === 'arrive-by' ? t('results.freeBetArriveBy') : t('results.freeBet')}
            </p>
          )}
        </>
      )}
      <ol className="legs">
        {it.legs.map((leg, i) =>
          leg.kind === 'ride' ? (
            <li key={i} className="leg ride">
              <strong>{rideLabel(lookup, leg.tripIdx)}</strong>
              <span>
                {formatClock(leg.departure)} {stationOfPlatform(lookup, leg.from.plannedIdx)},{' '}
                {platformLabel(
                  lookup,
                  leg.from.actualIdx ?? leg.from.plannedIdx,
                  tripMode(lookup, leg.tripIdx),
                )}
              </span>
              <span>
                {formatClock(leg.arrival)} {stationOfPlatform(lookup, leg.to.plannedIdx)},{' '}
                {platformLabel(
                  lookup,
                  leg.to.actualIdx ?? leg.to.plannedIdx,
                  tripMode(lookup, leg.tripIdx),
                )}
              </span>
            </li>
          ) : (
            <li key={i} className={leg.tight ? 'leg transfer tight' : 'leg transfer'}>
              <strong>
                {t('results.changeAt', { station: stationName(lookup, leg.complexIdx) })}
                {leg.tight && <span className="tag">{t('results.tight')}</span>}
                <CoachTag advice={adviceFor(coach, i)} />
              </strong>
              <span>
                {t('results.transferLine', {
                  from: platformLabel(
                    lookup,
                    leg.from.plannedIdx,
                    tripMode(lookup, leg.inboundTripIdx),
                  ),
                  to: platformLabel(lookup, leg.to.plannedIdx, tripMode(lookup, leg.onwardTripIdx)),
                  available: formatDuration(leg.availableS),
                  slack: Math.round(leg.slackS),
                })}
              </span>
              {leg.tight && (
                <span>
                  <SlackIcon band={slackBandOf(leg.slackS)} />
                  <RiskIcon band={leg.risk.band} known={leg.risk.pMake !== null} />
                  {riskText(leg.risk)}
                </span>
              )}
              {boardsAfterWhistle(leg) && (
                <span className="whistle-warning">{whistleWarning()}</span>
              )}
              <span className="leg-links">
                <a
                  className="button subtle"
                  href={href({ name: 'transfer', group: props.group, index: props.index, leg: i })}
                >
                  {t('results.transferDetails')}
                </a>
                {leg.tight && (
                  <a
                    className="button subtle"
                    href={href({ name: 'live', group: props.group, index: props.index, leg: i })}
                  >
                    {t('results.liveMode')}
                  </a>
                )}
              </span>
            </li>
          ),
        )}
      </ol>
      {decisive !== null && (
        <div className="bottom-actions">
          <a
            className="button primary"
            href={href({ name: 'live', group: props.group, index: props.index, leg: decisiveIdx })}
          >
            {t('results.goLive', { station: stationName(lookup, decisive.complexIdx) })}
          </a>
        </div>
      )}
    </section>
  );
}
