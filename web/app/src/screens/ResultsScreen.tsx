/**
 * Screen 2: Sprinter bets first, then the official-style options, clearly separated. Both
 * lists are in departure order, and leaving after a time they also show the departures from
 * up to half an hour before it that have not left yet (decision M17).
 * Arriving by a time (decision D24), the official options are the latest that arrive in time,
 * and a bet says how much later you can leave and how late you arrive if you miss it.
 * The top says whether the server applied live delays to this search. Each option counts down to
 * its departure. While the screen is visible and an option still departs ahead, the same
 * question is asked again every minute with the server's current live data
 * (`live/auto-refresh.ts`); "Refresh" asks at once.
 */
import { BaselineRow, BetCard } from '../components/Options.tsx';
import { RefreshStatus } from '../components/RefreshStatus.tsx';
import { useAutoRefresh, useTicker } from '../live/auto-refresh.ts';
import { profileLabel } from '../domain/profiles.ts';
import { estimateLabel } from '../domain/present.ts';
import { realtimeResultText } from '../domain/realtime.ts';
import { formatClock, formatDateTime } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

export function ResultsScreen() {
  const app = useApp();
  useTicker(5000);
  const now = app.now();
  const ahead = [...app.ranked, ...app.baseline].some((it) => it.departure > now);
  const auto = useAutoRefresh({
    refresh: app.refreshSearch,
    now: app.now,
    answeredAt: app.searchAt,
    ahead,
  });
  const view = app.search;
  if (view === null) {
    return (
      <section className="screen" aria-labelledby="results-title">
        <h2 id="results-title">{t('results.title')}</h2>
        <p>{t('results.noSearch')}</p>
        <a className="button primary" href={href({ name: 'search' })}>
          {t('results.planJourney')}
        </a>
      </section>
    );
  }
  const { query, lookup, realtime } = view;
  const arriveBy = view.timeMode === 'arrive-by';
  const searched = view.result.window;
  /** Why an arrive-by answer is empty: too late for the deadline, or no connection at all. */
  const empty = arriveBy ? view.result.arriveByEmpty : null;
  const name = (id: string): string =>
    app.server.stations.find((s) => s.id === id)?.name ??
    Object.values(lookup.complexes).find((c) => c?.id === id)?.name ??
    id;
  return (
    <section className="screen results-screen" aria-labelledby="results-title">
      <h2 id="results-title">
        {name(query.from)} → {name(query.to)}
      </h2>
      <p className="sub">
        {arriveBy
          ? t('results.arriveByTime', {
              time: formatDateTime(query.arriveBy ?? 0),
              profile: profileLabel(query.profile),
            })
          : t('results.fromTime', {
              time: formatDateTime(query.departAfter ?? 0),
              profile: profileLabel(query.profile),
            })}
        {arriveBy && searched !== null && (
          <>
            {' · '}
            {t('results.window', {
              from: formatClock(searched.start),
              to: formatClock(searched.end),
            })}
          </>
        )}
      </p>
      {empty !== null && (
        <p className="note" role="status" data-testid="arrive-by-empty">
          {empty === 'past'
            ? t('results.emptyPast', { time: formatClock(query.arriveBy ?? 0) })
            : t('results.emptyUnreachable')}
        </p>
      )}
      <p
        className={realtime.kind === 'live' ? 'note realtime-note' : 'note realtime-note planned'}
        role="note"
        data-testid="realtime-note"
      >
        {realtimeResultText(realtime)}
      </p>
      {app.selectionGone && (
        <p className="note" role="status">
          {t('results.selectionGone')}
        </p>
      )}
      <RefreshStatus
        auto={auto}
        answeredAt={app.searchAt}
        now={now}
        hasOptions={app.ranked.length + app.baseline.length > 0}
      />

      {empty === null && (
        <>
          <section className="bets-section" aria-labelledby="bets-title">
            <h3 id="bets-title">{t('results.betsTitle')}</h3>
            <p className="estimate-label">{estimateLabel()}</p>
            <p className="sub">
              {arriveBy ? t('results.betsIntroArriveBy') : t('results.betsIntro')}
            </p>
            {app.ranked.length === 0 ? (
              <p>{arriveBy ? t('results.noBetsArriveBy') : t('results.noBets')}</p>
            ) : (
              <ol className="bet-list">
                {app.ranked.map((it, i) => (
                  <li key={`${it.departure}-${i}`}>
                    <BetCard it={it} index={i} lookup={lookup} now={now} mode={view.timeMode} />
                  </li>
                ))}
              </ol>
            )}
          </section>
          <section className="baseline-section" aria-labelledby="baseline-title">
            <h3 id="baseline-title">{t('results.baselineTitle')}</h3>
            <p className="sub">
              {arriveBy ? t('results.baselineIntroArriveBy') : t('results.baselineIntro')}
            </p>
            {app.baseline.length === 0 ? (
              <p>
                {arriveBy
                  ? t('results.noBaselineArriveBy', { count: Math.round(query.windowS / 3600) })
                  : t('results.noBaseline')}
              </p>
            ) : (
              <ol className="baseline-list">
                {app.baseline.map((it, i) => (
                  <li key={`${it.departure}-${i}`}>
                    <BaselineRow it={it} index={i} lookup={lookup} now={now} />
                  </li>
                ))}
              </ol>
            )}
          </section>
        </>
      )}
    </section>
  );
}
