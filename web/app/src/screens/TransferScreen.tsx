/**
 * Screen 3: one change in detail. Safety flags first (decision M5: warn only), then the numbers,
 * where the time goes, the path, the risk, the fallback and every assumption.
 */
import type { TransferLeg } from '@sprinter/contracts';
import { OutcomeLogger } from '../components/OutcomeLogger.tsx';
import {
  boardsAfterWhistle,
  breakdownRows,
  driverText,
  ESTIMATE_LABEL,
  kmh,
  platformLabel,
  riskText,
  SAFETY_FLAG_LABEL,
  SEGMENT_LABEL,
  stationName,
  WHISTLE_WARNING,
} from '../domain/present.ts';
import {
  formatClock,
  formatDuration,
  formatSignedMinutes,
  formatSignedSeconds,
} from '../domain/time.ts';
import { href, type Group } from '../routes.ts';
import { pickItinerary, useApp } from '../state.tsx';
import { NotFound } from './ItineraryScreen.tsx';

export function TransferScreen(props: {
  readonly group: Group;
  readonly index: number;
  readonly leg: number;
}) {
  const app = useApp();
  const it = pickItinerary(app, props.group, props.index);
  const leg = it?.legs[props.leg];
  if (it === null || app.search === null || leg === undefined || leg.kind !== 'transfer') {
    return <NotFound />;
  }
  const t: TransferLeg = leg;
  const { lookup, query } = app.search;
  const n = t.needed;
  const flags = n.safetyFlags;
  // A search saved by an earlier app version has no `learned`.
  const rows = breakdownRows(n.breakdown, n.learned ?? null);
  const inbound = it.legs[props.leg - 1];
  const segments = n.path.segments;
  return (
    <section className="screen transfer-screen" aria-labelledby="tr-title">
      <h2 id="tr-title">Change at {stationName(lookup, t.complexIdx)}</h2>
      <p className="platform-pair">
        {platformLabel(lookup, t.from.plannedIdx)} → {platformLabel(lookup, t.to.plannedIdx)}
      </p>
      {it.kind === 'aggressive' && <p className="estimate-label">{ESTIMATE_LABEL}</p>}
      {boardsAfterWhistle(t) && (
        <p className="whistle-warning" role="note">
          {WHISTLE_WARNING}
        </p>
      )}

      {flags.length > 0 && (
        <section className="safety" aria-labelledby="safety-title">
          <h3 id="safety-title">Safety warning</h3>
          <ul>
            {flags.map((f) => (
              <li key={f}>{SAFETY_FLAG_LABEL[f]}</li>
            ))}
          </ul>
          <p>Sprinter only warns: your pace is not changed here. Never run where it is unsafe.</p>
        </section>
      )}

      <dl className="facts key-facts">
        <div>
          <dt>Available</dt>
          <dd>{formatDuration(t.availableS)}</dd>
        </div>
        <div>
          <dt>You need</dt>
          <dd>{Math.round(n.seconds)} s</dd>
        </div>
        <div>
          <dt>Slack</dt>
          <dd>{formatSignedSeconds(t.slackS)}</dd>
        </div>
        <div>
          <dt>Required pace</dt>
          <dd>
            {t.requiredPaceMps === null
              ? 'not meaningful here'
              : `${t.requiredPaceMps.toFixed(1)} m/s (${kmh(t.requiredPaceMps)})`}
          </dd>
        </div>
        {t.tight && (
          <div>
            <dt>Chance</dt>
            <dd>{riskText(t.risk)}</dd>
          </div>
        )}
        <div>
          <dt>Official change time</dt>
          <dd>
            {t.conservativeNeededS === null
              ? 'Change not allowed by official rules'
              : formatDuration(t.conservativeNeededS)}
          </dd>
        </div>
      </dl>

      <section aria-labelledby="breakdown-title">
        <h3 id="breakdown-title">Where the time goes</h3>
        <table className="breakdown">
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th scope="row">
                  {r.label}
                  {r.note !== undefined && <span className="sub"> ({r.note})</span>}
                </th>
                <td>{Math.round(r.seconds)} s</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row">Total you need</th>
              <td>{Math.round(n.seconds)} s</td>
            </tr>
            <tr>
              <th scope="row">Uncertainty (1 σ)</th>
              <td>±{Math.round(n.sigmaS)} s</td>
            </tr>
          </tfoot>
        </table>
      </section>

      <section aria-labelledby="path-title">
        <h3 id="path-title">The way</h3>
        <p className="sub">
          {n.geometry === 'heuristic'
            ? 'Estimated: no station map for this pair.'
            : n.geometry === 'osm+manual'
              ? 'From OpenStreetMap, checked by hand.'
              : 'From OpenStreetMap.'}
        </p>
        {segments.length > 0 ? (
          <ol className="segments">
            {segments.map((s, i) => (
              <li key={i} className={s.safety_flags.length > 0 ? 'flagged' : undefined}>
                <strong>{SEGMENT_LABEL[s.kind] ?? s.kind}</strong>
                {s.label !== null && <span> {s.label}</span>}
                <span className="sub">
                  {' '}
                  · {Math.round(s.length_m)} m
                  {s.rise_m !== 0 && ` · ${s.rise_m > 0 ? 'up' : 'down'} ${Math.abs(s.rise_m)} m`}
                </span>
                {s.safety_flags.length > 0 && (
                  <span className="flag-inline">
                    {' '}
                    ({s.safety_flags.map((f) => SAFETY_FLAG_LABEL[f]).join(', ')})
                  </span>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p>
            About {Math.round(n.path.horizontal_m)} m on foot, {n.path.stairs_down_rise_m} m of
            stairs down and {n.path.stairs_up_rise_m} m up
            {n.path.lifts > 0 ? `, ${n.path.lifts} lift ride(s)` : ''}.
          </p>
        )}
      </section>

      {t.tight && (
        <section aria-labelledby="risk-title">
          <h3 id="risk-title">What the chance depends on</h3>
          <ul>
            {t.risk.drivers.map((d, i) => (
              <li key={i}>{driverText(d)}</li>
            ))}
          </ul>
        </section>
      )}

      {t.fallback !== null && (
        <section aria-labelledby="fb-title">
          <h3 id="fb-title">If you miss it</h3>
          {t.fallback.arrival === null ? (
            <p>No fallback found today.</p>
          ) : (
            <p>
              Next safe option arrives {formatClock(t.fallback.arrival)}
              {t.fallback.costVsPlanS !== null &&
                ` (${formatSignedMinutes(t.fallback.costVsPlanS)} vs this plan`}
              {t.fallback.costVsBaselineS !== null &&
                `, ${formatSignedMinutes(Math.max(0, t.fallback.costVsBaselineS))} vs the official option`}
              {t.fallback.costVsPlanS !== null && ')'}.
            </p>
          )}
        </section>
      )}

      <section aria-labelledby="as-title">
        <h3 id="as-title">Assumptions</h3>
        <ul>
          {n.assumptions.map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
        <p className="sub">Profile: {query.profile.label}.</p>
      </section>

      <div className="bottom-actions">
        {t.tight && (
          <a
            className="button primary"
            href={href({ name: 'live', group: props.group, index: props.index, leg: props.leg })}
          >
            Live mode
          </a>
        )}
        <OutcomeLogger
          leg={t}
          lookup={lookup}
          profileId={query.profile.id}
          inboundArrival={inbound?.kind === 'ride' ? inbound.arrival : null}
        />
      </div>
    </section>
  );
}
