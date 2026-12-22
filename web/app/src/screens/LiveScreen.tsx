/**
 * Screen 4: live mode for one change. A huge GO / TIGHT / NO-GO / STALE (in the active
 * language: `verdictText`), the countdown to the
 * door-close moment and the currently assigned platform, readable at arm's length in sunlight.
 * Polls /api/live every 15 s and keeps the screen on while open. After a platform change it asks
 * the server to re-estimate the walk to the new platform; when the server's timetable has changed
 * since the search, it offers a new search instead. It shows which coach to ride in (decision
 * D30) in one line, asking the server again at most every `COACH_EVERY_MS`; with that advice the
 * verdict uses the estimate from the trains' positions, and a re-estimate sends the two train
 * numbers so the server can use the positions it already has.
 */
import type { Itinerary, RideLeg, SearchLookup, TransferLeg } from '@sprinter/contracts';
import { useEffect, useMemo, useState } from 'react';
import { OutcomeLogger } from '../components/OutcomeLogger.tsx';
import { SlowSearchNote } from '../components/SlowSearchNote.tsx';
import { failureText } from '../engine/http.ts';
import {
  assessLive,
  liveObservationOf,
  liveRequestFor,
  liveWarnings,
  liveWarningText,
  verdictText,
  type LiveTarget,
  type Verdict,
} from '../domain/live.ts';
import {
  estimateLabel,
  platformLabel,
  tripLabel,
  tripMode,
  whistleWarning,
} from '../domain/present.ts';
import { formatClock, formatCountdown, formatSignedMinutes } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { pollErrorText, startLivePolling, type LivePollState } from '../live/poller.ts';
import { retryText, useReestimate } from '../live/reestimate.ts';
import { adviceFor, shownItinerary, useCoach } from '../live/coach.ts';
import { coachText } from '../domain/coach.ts';
import { useWakeLock } from '../live/wake-lock.ts';
import { href, navigate, type Group } from '../routes.ts';
import { pickOption, useApp } from '../state.tsx';
import { NotFound } from './ItineraryScreen.tsx';

const NO_LEADS: Readonly<Record<string, number | undefined>> = {};
/** Live mode asks for coach advice again at most this often. */
export const COACH_EVERY_MS = 120_000;
const TRAIN_NUMBER = /^\d{1,6}$/;

const VERDICT_CLASS: Readonly<Record<Verdict, string>> = {
  GO: 'go',
  TIGHT: 'tight',
  'NO-GO': 'nogo',
  STALE: 'stale',
};

export function buildLiveTarget(
  it: Itinerary,
  leg: TransferLeg,
  lookup: SearchLookup,
  doorCloseLeadS: Readonly<Record<string, number | undefined>>,
  respectDoorCloseLead = false,
): LiveTarget | null {
  const rides = it.legs.filter((l): l is RideLeg => l.kind === 'ride');
  const inboundRide = rides.find((r) => r.tripIdx === leg.inboundTripIdx);
  const onwardRide = rides.find((r) => r.tripIdx === leg.onwardTripIdx);
  const inTrip = lookup.trips[leg.inboundTripIdx];
  const outTrip = lookup.trips[leg.onwardTripIdx];
  const complex = lookup.complexes[leg.complexIdx];
  if (!inboundRide || !onwardRide || !inTrip || !outTrip || !complex) {
    return null;
  }
  return {
    serviceDate: inTrip.serviceDate,
    stationCode: complex.iffCode,
    stationName: complex.name,
    inbound: {
      label: tripLabel(lookup, leg.inboundTripIdx),
      trainNumber: inTrip.trainNumber,
      plannedArrival: inboundRide.arrival,
    },
    onward: {
      label: tripLabel(lookup, leg.onwardTripIdx),
      trainNumber: outTrip.trainNumber,
      plannedDeparture: onwardRide.departure,
      plannedPlatform: lookup.platforms[leg.to.plannedIdx]?.code ?? null,
    },
    // Your own estimate with your profile as set (the leg's `needed` may be NS's official time
    // on an official-style option); older engines without it fall back to `needed`.
    neededS: (leg.personalNeeded ?? leg.needed).seconds,
    // Operator rule from the server's ModeConfig; 20 s is the documented default for every mode.
    doorLeadS: doorCloseLeadS[outTrip.mode] ?? 20,
    respectDoorCloseLead,
    warnings: liveWarnings(leg),
  };
}

function useLivePoll(
  target: LiveTarget | null,
  account: string | null,
  onSignedOut: () => void,
  onAccountChanged: () => void,
): LivePollState {
  const [state, setState] = useState<LivePollState>({
    response: null,
    receivedAt: null,
    error: null,
  });
  const request = target === null ? null : liveRequestFor(target);
  const key = request === null ? null : JSON.stringify(request);
  useEffect(() => {
    if (request === null) {
      return undefined;
    }
    return startLivePolling({
      request,
      account,
      onUpdate: setState,
      onSignedOut,
      onAccountChanged,
    });
    // `key` captures the request's content; the object itself is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, account, onSignedOut, onAccountChanged]);
  return state;
}

function useTicker(now: () => number): number {
  const [tick, setTick] = useState(now);
  useEffect(() => {
    const id = setInterval(() => setTick(now()), 1000);
    return () => clearInterval(id);
  }, [now]);
  return tick;
}

/** '08:03', '08:03 (on time)' or '08:03 (+2 min)'. */
function timeWithDelay(at: number, delayS: number | null): string {
  const time = formatClock(at);
  if (delayS === null) {
    return time;
  }
  return delayS === 0
    ? t('live.timeOnTime', { time })
    : t('live.timeDelay', { time, delay: formatSignedMinutes(delayS) });
}

/** The fallback in one line: '2531 at 09:20, arriving 09:57 (+15 min)'. */
function fallbackLine(fb: TransferLeg['fallback']): string {
  if (fb === null || fb.arrival === null) {
    return t('live.noFallback');
  }
  const trains =
    fb.itinerary === null
      ? t('live.nextTrain')
      : fb.itinerary.trainNumbers.filter((n) => n !== null).join(', ');
  const train =
    fb.itinerary === null
      ? trains
      : t('live.fallbackAt', { trains, time: formatClock(fb.itinerary.departure) });
  const text = t('live.fallbackArriving', { train, arrival: formatClock(fb.arrival) });
  return fb.costVsPlanS === null
    ? text
    : t('live.fallbackCost', { text, cost: formatSignedMinutes(fb.costVsPlanS) });
}

export function LiveScreen(props: {
  readonly group: Group;
  readonly index: number;
  readonly leg: number;
}) {
  const app = useApp();
  // The option with the answer it came from (decision M20): its lookup, profile and snapshot.
  const option = pickOption(app, props.group, props.index);
  const picked = option?.it ?? null;
  const view = option?.view ?? null;
  const coach = useCoach(app.engine, view, picked, app.now, COACH_EVERY_MS);
  const it = picked === null ? null : shownItinerary(picked, coach);
  const advice = adviceFor(coach, props.leg);
  const candidate = it?.legs[props.leg];
  const leg = candidate?.kind === 'transfer' ? candidate : null;
  const lookup = view?.lookup ?? null;
  const leads = app.server.status?.doorCloseLeadS ?? NO_LEADS;
  const target = useMemo(
    () =>
      it === null || leg === null || lookup === null
        ? null
        : buildLiveTarget(
            it,
            leg,
            lookup,
            leads,
            view?.query.profile.respectDoorCloseLead === true,
          ),
    [it, leg, lookup, leads, view],
  );
  const poll = useLivePoll(target, app.user?.id ?? null, app.signedOut, app.accountChanged);
  const now = useTicker(app.now);
  const wake = useWakeLock(target !== null);
  const [searching, setSearching] = useState(false);
  /** Why "Search again" failed (the error itself, written when drawn). */
  const [searchError, setSearchError] = useState<unknown>(null);

  const first = target === null ? null : assessLive({ target, response: poll.response, now });
  const changedCode = first?.platform.changed === true ? first.platform.code : null;
  const profile = view?.query.profile ?? null;
  const snapshotId = view?.snapshotId ?? null;
  const engine = app.engine;
  const arrivalAt = target?.inbound.plannedArrival ?? null;
  // With coach advice the server holds both trains' compositions: name them, so the re-estimate
  // uses their positions (it never asks NS for them).
  const inTrip = leg === null ? undefined : lookup?.trips[leg.inboundTripIdx];
  const outTrip = leg === null ? undefined : lookup?.trips[leg.onwardTripIdx];
  const trains =
    coach !== null &&
    inTrip !== undefined &&
    outTrip !== undefined &&
    inTrip.trainNumber !== null &&
    outTrip.trainNumber !== null &&
    TRAIN_NUMBER.test(inTrip.trainNumber) &&
    TRAIN_NUMBER.test(outTrip.trainNumber) &&
    inTrip.serviceDate === outTrip.serviceDate
      ? {
          trainNumbers: [inTrip.trainNumber, outTrip.trainNumber] as [string, string],
          serviceDate: inTrip.serviceDate,
        }
      : {};
  const reRequest =
    changedCode === null ||
    leg === null ||
    profile === null ||
    arrivalAt === null ||
    snapshotId === null
      ? null
      : {
          complexIdx: leg.complexIdx,
          fromPlatformIdx: leg.from.actualIdx ?? leg.from.plannedIdx,
          toPlatformCode: changedCode,
          inboundTripIdx: leg.inboundTripIdx,
          onwardTripIdx: leg.onwardTripIdx,
          at: arrivalAt,
          profileId: profile.id,
          snapshotId,
          ...trains,
        };
  const re = useReestimate(engine, reRequest, app.now);

  const searchAgain = async (): Promise<void> => {
    setSearching(true);
    try {
      await app.refreshSearch();
      navigate({ name: 'results' });
    } catch (err) {
      setSearchError(err);
    } finally {
      setSearching(false);
    }
  };

  if (
    it === null ||
    leg === null ||
    lookup === null ||
    target === null ||
    first === null ||
    profile === null
  ) {
    return <NotFound />;
  }
  const a =
    changedCode === null
      ? first
      : assessLive({
          target,
          response: poll.response,
          now,
          // While a try is planned there is no estimate yet; after the last one, none at all.
          reestimatedNeededS:
            re === null || re.code !== changedCode || re.retryAt !== null ? undefined : re.neededS,
          reestimatedMovementS: re === null || re.code !== changedCode ? null : re.movementS,
        });
  const fallbackText = fallbackLine(leg.fallback);

  return (
    <section className={`live live-${VERDICT_CLASS[a.verdict]}`} aria-labelledby="live-title">
      <h2 id="live-title" className="live-title">
        {t('live.title', { station: target.stationName })}
      </h2>
      <p className="live-trains">
        {target.inbound.label} → {target.onward.label}
      </p>
      <p className="verdict" aria-live="assertive" aria-atomic="true" data-testid="verdict">
        {verdictText(a.verdict)}
      </p>
      <p className="live-reason">{a.reasons[0]}</p>
      {target.warnings.map((w) => (
        <p key={w} className="live-warning" role="alert" data-testid={`warning-${w}`}>
          {liveWarningText(w)}
        </p>
      ))}
      {re !== null && re.code === changedCode && re.problem !== null && (
        <div className="live-problem" role="alert" data-testid="reestimate-problem">
          <p>
            {re.retryAt === null
              ? t('live.reestimateFailed', { problem: re.problem.message })
              : t('live.reestimatePending', {
                  problem: re.problem.message,
                  retry: retryText(re, now) ?? '',
                })}
          </p>
          {searchError !== null && (
            <p>{t('live.searchAgainFailed', { error: failureText(searchError) })}</p>
          )}
          {re.problem.kind === 'snapshot-changed' && (
            <button
              type="button"
              className="button"
              disabled={searching}
              onClick={() => void searchAgain()}
            >
              {searching ? t('live.searching') : t('live.searchAgain')}
            </button>
          )}
          {re.problem.kind === 'snapshot-changed' && <SlowSearchNote busy={searching} />}
        </div>
      )}
      {a.afterWhistle && (
        <p className="live-whistle whistle-warning" role="alert" data-testid="whistle">
          {whistleWarning()}
        </p>
      )}

      <div className="live-grid">
        <div>
          <span className="live-label">{t('live.doorsCloseIn')}</span>
          <span className="live-big" data-testid="countdown">
            {formatCountdown(a.boardingClosesAt - now)}
          </span>
        </div>
        <div>
          <span className="live-label">
            {a.platform.changed
              ? t('live.platformChanged')
              : a.platform.confirmed
                ? t('live.platformLive')
                : t('live.platformPlanned')}
          </span>
          <span className="live-big" data-testid="platform">
            {/* A train's platform by its code; a metro platform, tram or bus stop as it is
                called ("metro platform", "stop A"), since no live data names it. */}
            {a.platform.liveCode === null && lookup.platforms[leg.to.plannedIdx]?.mode !== 'rail'
              ? platformLabel(lookup, leg.to.plannedIdx, tripMode(lookup, leg.onwardTripIdx))
              : (a.platform.code ?? platformLabel(lookup, leg.to.plannedIdx))}
          </span>
        </div>
      </div>

      {a.verdict === 'NO-GO' ? (
        <section className="live-fallback" aria-labelledby="live-fb-title">
          <h3 id="live-fb-title">{t('live.fallbackTitle')}</h3>
          <p data-testid="fallback">{fallbackText}</p>
        </section>
      ) : (
        <p className="live-small">{t('live.ifYouMissIt', { fallback: fallbackText })}</p>
      )}

      <ul className="live-details">
        {a.reasons.slice(1).map((r) => (
          <li key={r}>{r}</li>
        ))}
        <li>
          {t('live.times', {
            arrival: timeWithDelay(a.inboundArrival, a.inboundDelayS),
            departure: timeWithDelay(a.onwardDeparture, a.onwardDelayS),
          })}
        </li>
        {a.slackS !== null && <li>{t('live.slack', { s: Math.round(a.slackS) })}</li>}
        {advice !== null && <li data-testid="coach">{coachText(advice)}</li>}
        <li data-testid="age">
          {a.ageS === null ? t('live.noDataYet') : t('live.dataAge', { age: a.ageS })}
          {poll.error !== null && ` ${pollErrorText(poll.error)}`}
        </li>
        <li>
          {wake === 'active'
            ? t('live.screenOn')
            : wake === 'unsupported'
              ? t('live.screenUnsupported')
              : t('live.screenMayTurnOff')}
        </li>
        <li>{estimateLabel()}</li>
      </ul>

      <div className="live-actions">
        <OutcomeLogger
          leg={leg}
          lookup={lookup}
          profileId={profile.id}
          live={liveObservationOf(a)}
          inboundArrival={target?.inbound.plannedArrival ?? null}
        />
        <a
          className="button"
          href={href({ name: 'itinerary', group: props.group, index: props.index })}
        >
          {t('live.exit')}
        </a>
      </div>
    </section>
  );
}
