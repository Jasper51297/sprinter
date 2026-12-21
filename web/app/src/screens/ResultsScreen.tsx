/**
 * Screen 2: Sprinter bets first, then the official-style options, clearly separated. Both
 * lists are in departure order, and leaving after a time they also show the departures from
 * up to half an hour before it that have not left yet (decision M17). "Earlier" and "Later"
 * add the hour before the first or after the last departure shown (decision M20): each press is
 * one more search, whose options join both lists without repeating one already shown; each
 * option keeps the answer it came from (`domain/pages.ts`). After five presses (`MAX_PAGES`)
 * both buttons stay disabled and the screen says why.
 * Arriving by a time (decision D24), the official options are the latest that arrive in time,
 * and a bet says how much later you can leave and how late you arrive if you miss it.
 * The top says whether the server applied live delays to this search. Each option counts down to
 * its departure. While the screen is visible and an option still departs ahead, the same
 * question is asked again every minute with the server's current live data, for the pages
 * that still hold an option ahead (`live/auto-refresh.ts`); "Refresh" asks at once. After a
 * refresh refused for its rate it waits for "Refresh" or a new search.
 */
import { useState } from 'react';
import { BaselineRow, BetCard } from '../components/Options.tsx';
import { RefreshStatus } from '../components/RefreshStatus.tsx';
import { SlowSearchNote } from '../components/SlowSearchNote.tsx';
import { failureText } from '../engine/http.ts';
import { useAutoRefresh, useTicker } from '../live/auto-refresh.ts';
import {
  considered,
  earlierPossible,
  MAX_PAGES,
  pagesFull,
  ridesKey,
  type Direction,
} from '../domain/pages.ts';
import { profileLabel } from '../domain/profiles.ts';
import { estimateLabel, stationIdText } from '../domain/present.ts';
import { realtimeResultText } from '../domain/realtime.ts';
import { formatClock, formatDateTime } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { href } from '../routes.ts';
import { useApp, type PageAdded } from '../state.tsx';

/** What the latest press of "Earlier" or "Later" found, written when drawn. */
type Said =
  | { readonly direction: Direction; readonly kind: 'found'; readonly found: PageAdded }
  | { readonly direction: Direction; readonly kind: 'failed'; readonly error: unknown };

function saidText(said: Said): string {
  if (said.kind === 'failed') {
    return failureText(said.error);
  }
  const { added, window, cut } = said.found;
  if (added > 0) {
    return t('results.more.added', { count: added });
  }
  if (said.direction === 'earlier' && cut) {
    return t('results.more.earlierLeft');
  }
  return window === null
    ? t('results.more.nothingAtAll')
    : t('results.more.nothing', { from: formatClock(window.start), to: formatClock(window.end) });
}

/** "Earlier" or "Later", and what its latest press found (a status line, always in place). */
function MoreButton(props: {
  readonly direction: Direction;
  readonly loading: Direction | null;
  /** Earlier departures have left (the server's clock cut an Earlier hour). */
  readonly blocked: boolean;
  /** The search holds as many pages as it may (`MAX_PAGES`): disabled, and said below. */
  readonly full: boolean;
  readonly said: Said | null;
  readonly onPress: (direction: Direction) => void;
}) {
  const { direction, loading, said } = props;
  const mine = said !== null && said.direction === direction ? said : null;
  return (
    <div className={`more-options more-${direction}`}>
      <button
        type="button"
        className="button subtle"
        disabled={loading !== null || props.blocked || props.full}
        onClick={() => props.onPress(direction)}
      >
        {loading === direction
          ? t('search.searching')
          : direction === 'earlier'
            ? t('results.more.earlier')
            : t('results.more.later')}
      </button>
      <p className={mine?.kind === 'failed' ? 'error' : 'sub'} role="status">
        {props.blocked ? t('results.more.earlierLeft') : mine === null ? '' : saidText(mine)}
      </p>
    </div>
  );
}

export function ResultsScreen() {
  const app = useApp();
  useTicker(5000);
  const now = app.now();
  const [loading, setLoading] = useState<Direction | null>(null);
  const [said, setSaid] = useState<Said | null>(null);
  const ahead = [...app.ranked, ...app.baseline].some((o) => o.it.departure > now);
  const auto = useAutoRefresh({
    refresh: app.refreshSearch,
    now: app.now,
    answeredAt: app.searchAt,
    stopped: app.autoRefreshStopped,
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
    stationIdText(id);
  // Decision M20: no buttons when there are no departures to go from (no window), and both
  // disabled once the search holds as many pages as it may.
  const more = empty === null && considered(app.pages) !== null;
  const full = pagesFull(app.pages);
  const press = (direction: Direction): void => {
    setLoading(direction);
    setSaid(null);
    app
      .addPage(direction)
      .then(
        (found) => setSaid({ direction, kind: 'found', found }),
        (error: unknown) => setSaid({ direction, kind: 'failed', error }),
      )
      .finally(() => setLoading(null));
  };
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

      {more && (
        <MoreButton
          direction="earlier"
          loading={loading}
          blocked={!earlierPossible(app.pages)}
          full={full}
          said={said}
          onPress={press}
        />
      )}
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
                {app.ranked.map((o, i) => (
                  <li key={ridesKey(o.it, o.view.lookup)}>
                    <BetCard
                      it={o.it}
                      index={i}
                      lookup={o.view.lookup}
                      now={now}
                      mode={o.view.timeMode}
                    />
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
                {app.baseline.map((o, i) => (
                  <li key={ridesKey(o.it, o.view.lookup)}>
                    <BaselineRow it={o.it} index={i} lookup={o.view.lookup} now={now} />
                  </li>
                ))}
              </ol>
            )}
          </section>
        </>
      )}
      {more && (
        <MoreButton
          direction="later"
          loading={loading}
          blocked={false}
          full={full}
          said={said}
          onPress={press}
        />
      )}
      {more && full && (
        <p className="note" role="status" data-testid="more-full">
          {t('results.more.full', { count: MAX_PAGES - 1 })}
        </p>
      )}
      <SlowSearchNote busy={loading !== null} />
    </section>
  );
}
