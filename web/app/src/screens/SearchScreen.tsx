/**
 * Screen 1: from / to (with a swap button and your recent stations), when to leave ("Now", the
 * default, or a day and a time in 5-minute steps), and the profile. The stations and the days
 * the timetable covers come from your Sprinter server.
 */
import type { StationOption, StatusView } from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import { ProfileChips } from '../components/ProfileChips.tsx';
import { StationPicker } from '../components/StationPicker.tsx';
import { TimePicker, type When } from '../components/TimePicker.tsx';
import { failureText } from '../engine/http.ts';
import { isCovered, timetableCoverage } from '../domain/coverage.ts';
import { defaultPick, pickEpoch, pickerDays, type PickedTime } from '../domain/departure.ts';
import { t } from '../i18n/index.ts';
import { navigate } from '../routes.ts';
import { useApp } from '../state.tsx';

/** What the server's routing engine is doing, when it is not ready to search right away. */
const ENGINE_STATE_TEXT = {
  ready: null,
  'no-data': 'search.engine.noData',
  loading: 'search.engine.loading',
  'warming-up': 'search.engine.warmingUp',
  failed: 'search.engine.failed',
} as const satisfies Readonly<Record<StatusView['engineState'], string | null>>;

export function SearchScreen() {
  const app = useApp();
  const { status, stations, error: serverError, loading } = app.server;
  const byId = (id: string | undefined): StationOption | null =>
    stations.find((s) => s.id === id) ?? null;
  const [from, setFrom] = useState<StationOption | null>(() => byId(app.search?.query.from));
  const [to, setTo] = useState<StationOption | null>(() => byId(app.search?.query.to));
  const [when, setWhen] = useState<When>({ kind: 'now' });
  const [pick, setPick] = useState<PickedTime>(() => defaultPick(app.now()));
  /** Why the search was not sent, written when drawn (it follows a change of language). */
  const [error, setError] = useState<(() => string) | null>(null);
  const [busy, setBusy] = useState(false);
  const serviceDates = status?.timetable.serviceDates ?? [];
  const coverage = timetableCoverage(serviceDates);
  const engineKey = status === null ? null : ENGINE_STATE_TEXT[status.engineState];
  const engineNote = engineKey === null ? null : t(engineKey);
  // The station list arrives after the screen: pick up the last search's stations then.
  const shownFrom = from ?? byId(app.search?.query.from);
  const shownTo = to ?? byId(app.search?.query.to);
  const recent = app.recentStations
    .map((id) => byId(id))
    .filter((s): s is StationOption => s !== null);

  const changeWhen = (next: When): void => {
    setWhen(next);
    if (next.kind === 'at') {
      setPick(next.pick);
    }
  };

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (shownFrom === null || shownTo === null) {
      setError(() => () => t('search.chooseBoth'));
      return;
    }
    if (shownFrom.id === shownTo.id) {
      setError(() => () => t('search.sameStation'));
      return;
    }
    const departAfter = when.kind === 'now' ? app.now() : pickEpoch(when.pick);
    if (coverage !== null && !isCovered(serviceDates, departAfter)) {
      const leavingNow = when.kind === 'now';
      setError(() => () => {
        const range = timetableCoverage(serviceDates)?.label ?? '';
        return leavingNow
          ? t('search.outsideNow', { range })
          : t('search.outsideChosen', { range });
      });
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await app.runSearch(shownFrom.id, shownTo.id, departAfter);
      navigate({ name: 'results' });
    } catch (err) {
      setError(() => () => failureText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="screen search-screen" aria-labelledby="search-title">
      <h2 id="search-title">{t('search.title')}</h2>
      {serverError !== null && (
        <div className="server-problem">
          <p className="error" role="alert">
            {serverError}
          </p>
          <button
            type="button"
            className="button subtle"
            disabled={loading}
            onClick={() => void app.refreshServer()}
          >
            {loading ? t('common.trying') : t('common.tryAgain')}
          </button>
        </div>
      )}
      {serverError === null && stations.length === 0 && loading && (
        <p role="status">{t('search.loadingStations')}</p>
      )}
      {engineNote !== null && <p className="note">{engineNote}</p>}
      <form className="search-form" onSubmit={(e) => void submit(e)} noValidate>
        <div className="stations">
          <StationPicker
            label={t('search.from')}
            stations={stations}
            value={shownFrom}
            onChange={setFrom}
            recent={recent}
          />
          <button
            type="button"
            className="button subtle swap"
            aria-label={t('search.swap')}
            title={t('search.swap')}
            onClick={() => {
              setFrom(shownTo);
              setTo(shownFrom);
            }}
          >
            <span aria-hidden="true">⇅</span>
          </button>
          <StationPicker
            label={t('search.to')}
            stations={stations}
            value={shownTo}
            onChange={setTo}
            recent={recent}
          />
        </div>
        <TimePicker
          days={pickerDays(app.now(), serviceDates)}
          when={when}
          pick={pick}
          onChange={changeWhen}
        />
        {coverage !== null && (
          <p className="sub">{t('search.coverage', { range: coverage.label })}</p>
        )}
        <ProfileChips
          profiles={app.profiles}
          value={app.activeProfileId}
          onChange={(id) => void app.setActiveProfile(id)}
        />
        {app.profilesError !== null && (
          <p className="error" role="alert">
            {app.profilesError}
          </p>
        )}
        {error !== null && (
          <p className="error" role="alert">
            {error()}
          </p>
        )}
        <div className="bottom-actions">
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t('search.searching') : t('search.go')}
          </button>
        </div>
      </form>
    </section>
  );
}
