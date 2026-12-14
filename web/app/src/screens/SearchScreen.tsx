/**
 * Screen 1: from / to, "leave now" (default) or a chosen time, and the profile. The stations and
 * the days the timetable covers come from your Sprinter server.
 */
import type { StationOption, StatusView } from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import { ProfileChips } from '../components/ProfileChips.tsx';
import { StationPicker } from '../components/StationPicker.tsx';
import { failureText } from '../engine/http.ts';
import { isCovered, timetableCoverage } from '../domain/coverage.ts';
import { parseLocalDateTime, toLocalDateTimeValue } from '../domain/time.ts';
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
  const [leaveNow, setLeaveNow] = useState(true);
  const [when, setWhen] = useState(() => toLocalDateTimeValue(app.now()));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const serviceDates = status?.timetable.serviceDates ?? [];
  const coverage = timetableCoverage(serviceDates);
  const engineKey = status === null ? null : ENGINE_STATE_TEXT[status.engineState];
  const engineNote = engineKey === null ? null : t(engineKey);
  // The station list arrives after the screen: pick up the last search's stations then.
  const shownFrom = from ?? byId(app.search?.query.from);
  const shownTo = to ?? byId(app.search?.query.to);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (shownFrom === null || shownTo === null) {
      setError(t('search.chooseBoth'));
      return;
    }
    if (shownFrom.id === shownTo.id) {
      setError(t('search.sameStation'));
      return;
    }
    const departAfter = leaveNow ? app.now() : parseLocalDateTime(when);
    if (departAfter === null) {
      setError(t('search.invalidTime'));
      return;
    }
    if (coverage !== null && !isCovered(serviceDates, departAfter)) {
      setError(
        leaveNow
          ? t('search.outsideNow', { range: coverage.label })
          : t('search.outsideChosen', { range: coverage.label }),
      );
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await app.runSearch(shownFrom.id, shownTo.id, departAfter);
      navigate({ name: 'results' });
    } catch (err) {
      setError(failureText(err));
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
        <StationPicker
          label={t('search.from')}
          stations={stations}
          value={shownFrom}
          onChange={setFrom}
        />
        <button
          type="button"
          className="button subtle swap"
          onClick={() => {
            setFrom(shownTo);
            setTo(shownFrom);
          }}
        >
          {t('search.swap')}
        </button>
        <StationPicker
          label={t('search.to')}
          stations={stations}
          value={shownTo}
          onChange={setTo}
        />
        <fieldset className="when">
          <legend>{t('search.when')}</legend>
          <label className="radio">
            <input type="radio" name="when" checked={leaveNow} onChange={() => setLeaveNow(true)} />
            {t('search.leaveNow')}
          </label>
          <label className="radio">
            <input
              type="radio"
              name="when"
              checked={!leaveNow}
              onChange={() => setLeaveNow(false)}
            />
            {t('search.leaveAt')}
          </label>
          {!leaveNow && (
            <label className="datetime">
              {t('search.departure')}
              <input
                type="datetime-local"
                value={when}
                min={coverage?.min}
                max={coverage?.max}
                onChange={(e) => setWhen(e.target.value)}
              />
            </label>
          )}
          {coverage !== null && (
            <p className="sub">{t('search.coverage', { range: coverage.label })}</p>
          )}
        </fieldset>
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
            {error}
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
