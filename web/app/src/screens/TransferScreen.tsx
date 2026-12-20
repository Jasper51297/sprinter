/**
 * Screen 3: one change in detail. Safety flags first (decision M5: warn only), then the numbers,
 * where to ride (the coach advice, decision D30, when the server has it), where the time goes,
 * the path, the risk, the fallback and every assumption. With coach advice the numbers are the
 * ones the server worked out from the trains' positions.
 */
import type { TransferLeg } from '@sprinter/contracts';
import { OutcomeLogger } from '../components/OutcomeLogger.tsx';
import {
  boardsAfterWhistle,
  breakdownRows,
  driverText,
  estimateLabel,
  kmh,
  platformLabel,
  riskText,
  slackBandText,
  safetyFlagText,
  segmentText,
  stationName,
  tripMode,
  whistleWarning,
} from '../domain/present.ts';
import {
  formatClock,
  formatDuration,
  formatSignedMinutes,
  formatSignedSeconds,
} from '../domain/time.ts';
import { profileLabel } from '../domain/profiles.ts';
import { coachDoorText, coachSourceText, coachText, onPlatformNote } from '../domain/coach.ts';
import { adviceFor, shownItinerary, useCoach } from '../live/coach.ts';
import { RiskIcon, SlackIcon, slackBandOf } from '../components/Indicators.tsx';
import { assumptionText } from '../domain/explain.ts';
import { formatFixed, t } from '../i18n/index.ts';
import { href, type Group } from '../routes.ts';
import { pickOption, useApp } from '../state.tsx';
import { NotFound } from './ItineraryScreen.tsx';

/** 'Next safe option arrives 09:57 (+15 min vs this plan, +5 min vs the official option).' */
function fallbackText(arrival: number, vsPlanS: number | null, vsBaselineS: number | null): string {
  const time = formatClock(arrival);
  const plan = vsPlanS === null ? null : formatSignedMinutes(vsPlanS);
  const base = vsBaselineS === null ? null : formatSignedMinutes(Math.max(0, vsBaselineS));
  if (plan !== null) {
    return base === null
      ? t('results.fallbackArrivesPlan', { time, plan })
      : t('results.fallbackArrivesPlanBase', { time, plan, base });
  }
  return base === null
    ? t('results.fallbackArrives', { time })
    : t('results.fallbackArrivesBase', { time, base });
}

export function TransferScreen(props: {
  readonly group: Group;
  readonly index: number;
  readonly leg: number;
}) {
  const app = useApp();
  // The option with the answer it came from (decision M20).
  const option = pickOption(app, props.group, props.index);
  const it = option?.it ?? null;
  const view = option?.view ?? null;
  const coach = useCoach(app.engine, view, it, app.now);
  const leg = it === null ? undefined : shownItinerary(it, coach).legs[props.leg];
  const advice = adviceFor(coach, props.leg);
  if (it === null || view === null || leg === undefined || leg.kind !== 'transfer') {
    return <NotFound />;
  }
  const tr: TransferLeg = leg;
  const { lookup, query } = view;
  const n = tr.needed;
  const flags = n.safetyFlags;
  // A search saved by an earlier app version has no `learned`.
  const rows = breakdownRows(n.breakdown, n.learned ?? null, onPlatformNote(n));
  const inbound = it.legs[props.leg - 1];
  const segments = n.path.segments;
  return (
    <section className="screen transfer-screen" aria-labelledby="tr-title">
      <h2 id="tr-title">
        {t('results.changeAt', { station: stationName(lookup, tr.complexIdx) })}
      </h2>
      <p className="platform-pair">
        {platformLabel(lookup, tr.from.plannedIdx, tripMode(lookup, tr.inboundTripIdx))} →{' '}
        {platformLabel(lookup, tr.to.plannedIdx, tripMode(lookup, tr.onwardTripIdx))}
      </p>
      {it.kind === 'aggressive' && <p className="estimate-label">{estimateLabel()}</p>}
      {boardsAfterWhistle(tr) && (
        <p className="whistle-warning" role="note">
          {whistleWarning()}
        </p>
      )}

      {flags.length > 0 && (
        <section className="safety" aria-labelledby="safety-title">
          <h3 id="safety-title">{t('results.safetyTitle')}</h3>
          <ul>
            {flags.map((f) => (
              <li key={f}>{safetyFlagText(f)}</li>
            ))}
          </ul>
          <p>{t('results.safetyNote')}</p>
        </section>
      )}

      <dl className="facts key-facts">
        <div>
          <dt>{t('results.available')}</dt>
          <dd>{formatDuration(tr.availableS)}</dd>
        </div>
        <div>
          <dt>{t('results.youNeed')}</dt>
          <dd>{t('time.seconds', { n: Math.round(n.seconds) })}</dd>
        </div>
        <div>
          <dt>{t('results.slack')}</dt>
          <dd>
            <SlackIcon band={slackBandOf(tr.slackS)} />
            {t('results.slackWithBand', {
              slack: formatSignedSeconds(tr.slackS),
              band: slackBandText(slackBandOf(tr.slackS)),
            })}
          </dd>
        </div>
        <div>
          <dt>{t('results.requiredPace')}</dt>
          <dd>
            {tr.requiredPaceMps === null
              ? t('results.paceNotMeaningful')
              : t('results.paceValue', {
                  mps: formatFixed(tr.requiredPaceMps, 1),
                  kmh: kmh(tr.requiredPaceMps),
                })}
          </dd>
        </div>
        {tr.tight && (
          <div>
            <dt>{t('results.chance')}</dt>
            <dd>
              <RiskIcon band={tr.risk.band} known={tr.risk.pMake !== null} />
              {riskText(tr.risk)}
            </dd>
          </div>
        )}
        <div>
          <dt>{t('results.officialChangeTime')}</dt>
          <dd>
            {tr.conservativeNeededS === null
              ? t('results.changeNotAllowed')
              : formatDuration(tr.conservativeNeededS)}
          </dd>
        </div>
      </dl>

      {advice !== null && (
        <section className="coach" aria-labelledby="coach-title">
          <h3 id="coach-title">{t('results.coach.title')}</h3>
          <p className="coach-advice" data-testid="coach-advice">
            {coachText(advice)}
          </p>
          <p>{coachDoorText(advice)}</p>
          <p className="sub">{coachSourceText(advice)}</p>
        </section>
      )}

      <section aria-labelledby="breakdown-title">
        <h3 id="breakdown-title">{t('results.breakdownTitle')}</h3>
        <table className="breakdown">
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th scope="row">
                  {r.label}
                  {r.note !== undefined && <span className="sub"> ({r.note})</span>}
                </th>
                <td>{t('time.seconds', { n: Math.round(r.seconds) })}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row">{t('results.totalNeeded')}</th>
              <td>{t('time.seconds', { n: Math.round(n.seconds) })}</td>
            </tr>
            <tr>
              <th scope="row">{t('results.uncertainty')}</th>
              <td>{t('results.plusMinusSeconds', { n: Math.round(n.sigmaS) })}</td>
            </tr>
          </tfoot>
        </table>
      </section>

      <section aria-labelledby="path-title">
        <h3 id="path-title">{t('results.pathTitle')}</h3>
        <p className="sub">
          {n.geometry === 'heuristic'
            ? t('results.geometryHeuristic')
            : n.geometry === 'osm+manual'
              ? t('results.geometryManual')
              : t('results.geometryOsm')}
        </p>
        {segments.length > 0 ? (
          <ol className="segments">
            {segments.map((s, i) => (
              <li key={i} className={s.safety_flags.length > 0 ? 'flagged' : undefined}>
                <strong>{segmentText(s.kind)}</strong>
                {s.label !== null && <span> {s.label}</span>}
                <span className="sub">
                  {' '}
                  · {t('results.meters', { m: Math.round(s.length_m) })}
                  {s.rise_m !== 0 &&
                    ` · ${t(s.rise_m > 0 ? 'results.up' : 'results.down', { m: Math.abs(s.rise_m) })}`}
                </span>
                {s.safety_flags.length > 0 && (
                  <span className="flag-inline">
                    {' '}
                    ({s.safety_flags.map(safetyFlagText).join(', ')})
                  </span>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p>
            {n.path.lifts > 0
              ? t('results.pathSummaryLifts', {
                  walk: Math.round(n.path.horizontal_m),
                  down: n.path.stairs_down_rise_m,
                  up: n.path.stairs_up_rise_m,
                  count: n.path.lifts,
                })
              : t('results.pathSummary', {
                  walk: Math.round(n.path.horizontal_m),
                  down: n.path.stairs_down_rise_m,
                  up: n.path.stairs_up_rise_m,
                })}
          </p>
        )}
      </section>

      {tr.tight && (
        <section aria-labelledby="risk-title">
          <h3 id="risk-title">{t('results.riskTitle')}</h3>
          <ul>
            {tr.risk.drivers.map((d, i) => (
              <li key={i}>{driverText(d)}</li>
            ))}
          </ul>
        </section>
      )}

      {tr.fallback !== null && (
        <section aria-labelledby="fb-title">
          <h3 id="fb-title">{t('results.fallbackTitle')}</h3>
          {tr.fallback.arrival === null ? (
            <p>{t('results.noFallback')}</p>
          ) : (
            <p>
              {fallbackText(
                tr.fallback.arrival,
                tr.fallback.costVsPlanS,
                tr.fallback.costVsBaselineS,
              )}
            </p>
          )}
        </section>
      )}

      <section aria-labelledby="as-title">
        <h3 id="as-title">{t('results.assumptionsTitle')}</h3>
        <ul>
          {n.assumptions.map((a, i) => (
            <li key={i}>{assumptionText(a)}</li>
          ))}
        </ul>
        <p className="sub">{t('results.profile', { profile: profileLabel(query.profile) })}</p>
      </section>

      <div className="bottom-actions">
        {tr.tight && (
          <a
            className="button primary"
            href={href({ name: 'live', group: props.group, index: props.index, leg: props.leg })}
          >
            {t('results.liveMode')}
          </a>
        )}
        <OutcomeLogger
          leg={tr}
          lookup={lookup}
          profileId={query.profile.id}
          inboundArrival={inbound?.kind === 'ride' ? inbound.arrival : null}
        />
      </div>
    </section>
  );
}
