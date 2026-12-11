/**
 * Screen 2: official-style options and Sprinter bets, clearly separated.
 * Bets are ranked by expected saving; unknown-risk bets come last (decision M3).
 */
import { BaselineRow, BetCard } from '../components/Options.tsx';
import { ESTIMATE_LABEL } from '../domain/present.ts';
import { formatDateTime } from '../domain/time.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

export function ResultsScreen() {
  const app = useApp();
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
  const name = (id: string): string => app.stations.find((s) => s.id === id)?.name ?? id;
  const { query, lookup } = view;
  const floor = query.profile.confidenceFloor;
  return (
    <section className="screen results-screen" aria-labelledby="results-title">
      <h2 id="results-title">
        {name(query.from)} → {name(query.to)}
      </h2>
      <p className="sub">
        From {formatDateTime(query.departAfter)} · profile {query.profile.label}
      </p>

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
