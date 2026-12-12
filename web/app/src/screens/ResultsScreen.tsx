/**
 * Screen 2: official-style options and Sprinter bets, clearly separated.
 * Bets are ranked by expected saving; unknown-risk bets come last (decision M3).
 * The top says whether the server applied live delays to this search, and "Refresh" asks the
 * same question again, with the server's current live data.
 */
import { useState } from 'react';
import { BaselineRow, BetCard } from '../components/Options.tsx';
import { failureText } from '../engine/http.ts';
import { ESTIMATE_LABEL } from '../domain/present.ts';
import { realtimeResultText } from '../domain/realtime.ts';
import { formatDateTime } from '../domain/time.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

export function ResultsScreen() {
  const app = useApp();
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const view = app.search;
  if (view === null) {
    return (
      <section className="screen" aria-labelledby="results-title">
        <h2 id="results-title">Results</h2>
        <p>No search yet.</p>
        <a className="button primary" href={href({ name: 'search' })}>
          Plan a journey
        </a>
      </section>
    );
  }
  const { query, lookup, realtime } = view;
  const name = (id: string): string =>
    app.server.stations.find((s) => s.id === id)?.name ??
    Object.values(lookup.complexes).find((c) => c?.id === id)?.name ??
    id;
  const floor = query.profile.confidenceFloor;
  const refresh = async (): Promise<void> => {
    setRefreshing(true);
    setRefreshError(null);
    try {
      await app.refreshSearch();
    } catch (err) {
      setRefreshError(failureText(err));
    } finally {
      setRefreshing(false);
    }
  };
  return (
    <section className="screen results-screen" aria-labelledby="results-title">
      <h2 id="results-title">
        {name(query.from)} → {name(query.to)}
      </h2>
      <p className="sub">
        From {formatDateTime(query.departAfter)} · profile {query.profile.label}
      </p>
      <p
        className={realtime.kind === 'live' ? 'note realtime-note' : 'note realtime-note planned'}
        role="note"
        data-testid="realtime-note"
      >
        {realtimeResultText(realtime)}
      </p>
      <button
        type="button"
        className="button subtle"
        disabled={refreshing}
        onClick={() => void refresh()}
      >
        {refreshing ? 'Refreshing…' : 'Refresh'}
      </button>
      {refreshError !== null && (
        <p className="error" role="alert">
          {refreshError}
        </p>
      )}

      <section className="baseline-section" aria-labelledby="baseline-title">
        <h3 id="baseline-title">Official-style options</h3>
        <p className="sub">With NS change times: what an official planner would show.</p>
        {app.baseline.length === 0 ? (
          <p>No official-style options in the next hour.</p>
        ) : (
          <ol className="baseline-list">
            {app.baseline.map((it, i) => (
              <li key={`${it.departure}-${i}`}>
                <BaselineRow it={it} index={i} lookup={lookup} />
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="bets-section" aria-labelledby="bets-title">
        <h3 id="bets-title">Sprinter bets</h3>
        <p className="estimate-label">{ESTIMATE_LABEL}</p>
        <p className="sub">
          Tighter connections an official planner leaves out, best expected saving first. Options
          whose chance is unknown are listed last.
        </p>
        {app.ranked.hiddenByFloor > 0 && floor !== null && (
          <p className="note">
            {app.ranked.hiddenByFloor} option(s) hidden: below your {Math.round(floor * 100)} %
            confidence floor.
          </p>
        )}
        {app.ranked.ranked.length === 0 ? (
          <p>No tighter connections for this profile.</p>
        ) : (
          <ol className="bet-list">
            {app.ranked.ranked.map((it, i) => (
              <li key={`${it.departure}-${i}`}>
                <BetCard it={it} index={i} lookup={lookup} />
              </li>
            ))}
          </ol>
        )}
      </section>
    </section>
  );
}
