/** One option, leg by leg: rides and changes, with links to transfer detail and live mode. */
import type { Itinerary } from '@sprinter/engine';
import { expectedText, missText } from '../components/Options.tsx';
import type { SearchLookup } from '../engine/api.ts';
import {
  boardsAfterWhistle,
  decisiveTransfer,
  ESTIMATE_LABEL,
  platformLabel,
  riskText,
  stationName,
  tripLabel,
  WHISTLE_WARNING,
} from '../domain/present.ts';
import { formatClock, formatDuration } from '../domain/time.ts';
import { href, type Group } from '../routes.ts';
import { pickItinerary, useApp } from '../state.tsx';

function stationOfPlatform(lookup: SearchLookup, platformIdx: number): string {
  const p = lookup.platforms[platformIdx];
  return p === undefined ? 'Unknown station' : stationName(lookup, p.complexIdx);
}

export function NotFound() {
  return (
    <section className="screen" aria-labelledby="nf-title">
      <h2 id="nf-title">Not available</h2>
      <p>This option is not in your current search. Search again.</p>
      <a className="button primary" href={href({ name: 'search' })}>
        Plan a journey
      </a>
    </section>
  );
}

export function ItineraryScreen(props: { readonly group: Group; readonly index: number }) {
  const app = useApp();
  const it: Itinerary | null = pickItinerary(app, props.group, props.index);
  if (it === null || app.search === null) {
    return <NotFound />;
  }
  const { lookup } = app.search;
  const decisive = decisiveTransfer(it);
  const decisiveIdx = decisive === null ? -1 : it.legs.indexOf(decisive);
  return (
    <section className="screen itinerary-screen" aria-labelledby="it-title">
      <h2 id="it-title">
        {formatClock(it.departure)} → {formatClock(it.arrival)}
      </h2>
      <p className="sub">
        {formatDuration(it.arrival - it.departure)} ·{' '}
        {it.kind === 'aggressive' ? 'Sprinter bet' : 'Official-style option'}
      </p>
      {it.kind === 'aggressive' && (
        <>
          <p className="estimate-label">{ESTIMATE_LABEL}</p>
          <dl className="facts">
            <div>
              <dt>Saves if made</dt>
              <dd>{formatDuration(it.savingS ?? 0)}</dd>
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
          {it.bet?.freeBet === true && <p className="free-bet">Free bet</p>}
        </>
      )}
      <ol className="legs">
        {it.legs.map((leg, i) =>
          leg.kind === 'ride' ? (
            <li key={i} className="leg ride">
              <strong>{tripLabel(lookup, leg.tripIdx)}</strong>
              <span>
                {formatClock(leg.departure)} {stationOfPlatform(lookup, leg.from.plannedIdx)},{' '}
                {platformLabel(lookup, leg.from.actualIdx ?? leg.from.plannedIdx)}
              </span>
              <span>
                {formatClock(leg.arrival)} {stationOfPlatform(lookup, leg.to.plannedIdx)},{' '}
                {platformLabel(lookup, leg.to.actualIdx ?? leg.to.plannedIdx)}
              </span>
            </li>
          ) : (
            <li key={i} className={leg.tight ? 'leg transfer tight' : 'leg transfer'}>
              <strong>
                Change at {stationName(lookup, leg.complexIdx)}
                {leg.tight && <span className="tag">tight</span>}
              </strong>
              <span>
                {platformLabel(lookup, leg.from.plannedIdx)} →{' '}
                {platformLabel(lookup, leg.to.plannedIdx)} · {formatDuration(leg.availableS)}{' '}
                available · slack {Math.round(leg.slackS)} s
              </span>
              {leg.tight && <span>{riskText(leg.risk)}</span>}
              {boardsAfterWhistle(leg) && (
                <span className="whistle-warning">{WHISTLE_WARNING}</span>
              )}
              <span className="leg-links">
                <a
                  className="button subtle"
                  href={href({ name: 'transfer', group: props.group, index: props.index, leg: i })}
                >
                  Transfer details
                </a>
                {leg.tight && (
                  <a
                    className="button subtle"
                    href={href({ name: 'live', group: props.group, index: props.index, leg: i })}
                  >
                    Live mode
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
            Go live for the change at {stationName(lookup, decisive.complexIdx)}
          </a>
        </div>
      )}
    </section>
  );
}
