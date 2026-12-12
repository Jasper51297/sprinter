/**
 * Screen 1: from / to, "leave now" (default) or a chosen time, and the profile. The stations and
 * the days the timetable covers come from your Sprinter server; without a device token the
 * screen asks for one instead.
 */
import type { StationOption, StatusView } from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import { ProfileChips } from '../components/ProfileChips.tsx';
import { StationPicker } from '../components/StationPicker.tsx';
import { TokenPrompt } from '../components/TokenPrompt.tsx';
import { failureText } from '../engine/http.ts';
import { isCovered, timetableCoverage } from '../domain/coverage.ts';
import { parseLocalDateTime, toLocalDateTimeValue } from '../domain/time.ts';
import { navigate } from '../routes.ts';
import { useApp } from '../state.tsx';

/** What the server's routing engine is doing, when it is not ready to search right away. */
const ENGINE_STATE_TEXT: Readonly<Record<StatusView['engineState'], string | null>> = {
  ready: null,
  'no-data':
    'Your Sprinter server has no timetable yet. Its worker builds one when it first starts.',
  loading: 'Your Sprinter server is loading its timetable; a search may take a little longer.',
  'warming-up': 'Your Sprinter server is starting its routing engine; a search may take longer.',
  failed: 'Your Sprinter server could not load its timetable. Check the server.',
};

export function SearchScreen() {
  const app = useApp();
  if (app.token === null) {
    return <TokenPrompt title="Connect to your Sprinter server" />;
  }
  return <SearchForm />;
}

function SearchForm() {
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
  const engineNote = status === null ? null : ENGINE_STATE_TEXT[status.engineState];
  // The station list arrives after the screen: pick up the last search's stations then.
  const shownFrom = from ?? byId(app.search?.query.from);
  const shownTo = to ?? byId(app.search?.query.to);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (shownFrom === null || shownTo === null) {
      setError('Choose both stations.');
      return;
    }
    if (shownFrom.id === shownTo.id) {
      setError('From and to are the same station.');
      return;
    }
    const departAfter = leaveNow ? app.now() : parseLocalDateTime(when);
    if (departAfter === null) {
      setError('Enter a valid date and time.');
      return;
    }
    if (coverage !== null && !isCovered(serviceDates, departAfter)) {
      setError(
        leaveNow
          ? `The timetable on your server covers ${coverage.label} only. Its worker builds a new one every night: check the server.`
          : `The timetable on your server covers ${coverage.label}. Choose a departure on one of those days.`,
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
      <h2 id="search-title">Plan a journey</h2>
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
            {loading ? 'Trying…' : 'Try again'}
          </button>
        </div>
      )}
      {serverError === null && stations.length === 0 && loading && (
        <p role="status">Loading stations from your Sprinter server…</p>
      )}
      {engineNote !== null && <p className="note">{engineNote}</p>}
      <form className="search-form" onSubmit={(e) => void submit(e)} noValidate>
        <StationPicker label="From" stations={stations} value={shownFrom} onChange={setFrom} />
        <button
          type="button"
          className="button subtle swap"
          onClick={() => {
            setFrom(shownTo);
            setTo(shownFrom);
          }}
        >
          Swap from and to
        </button>
        <StationPicker label="To" stations={stations} value={shownTo} onChange={setTo} />
        <fieldset className="when">
          <legend>When</legend>
          <label className="radio">
            <input type="radio" name="when" checked={leaveNow} onChange={() => setLeaveNow(true)} />
            Leave now
          </label>
          <label className="radio">
            <input
              type="radio"
              name="when"
              checked={!leaveNow}
              onChange={() => setLeaveNow(false)}
            />
            Leave at…
          </label>
          {!leaveNow && (
            <label className="datetime">
              Departure (Amsterdam time)
              <input
                type="datetime-local"
                value={when}
                min={coverage?.min}
                max={coverage?.max}
                onChange={(e) => setWhen(e.target.value)}
              />
            </label>
          )}
          {coverage !== null && <p className="sub">Timetable on your server: {coverage.label}.</p>}
        </fieldset>
        <ProfileChips
          profiles={app.profiles}
          value={app.activeProfileId}
          onChange={(id) => void app.setActiveProfile(id)}
        />
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="bottom-actions">
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? 'Searching…' : 'Search'}
          </button>
        </div>
      </form>
    </section>
  );
}
