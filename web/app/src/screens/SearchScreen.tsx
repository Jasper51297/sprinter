/** Screen 1: from / to, "leave now" (default) or a chosen time, and the profile. */
import { useState, type FormEvent } from 'react';
import { ProfileChips } from '../components/ProfileChips.tsx';
import { StationPicker } from '../components/StationPicker.tsx';
import type { StationOption } from '../engine/api.ts';
import { isCovered, timetableCoverage } from '../domain/coverage.ts';
import { parseLocalDateTime, toLocalDateTimeValue } from '../domain/time.ts';
import { navigate } from '../routes.ts';
import { useApp } from '../state.tsx';

export function SearchScreen() {
  const app = useApp();
  const byId = (id: string | undefined): StationOption | null =>
    app.stations.find((s) => s.id === id) ?? null;
  const [from, setFrom] = useState<StationOption | null>(() => byId(app.search?.query.from));
  const [to, setTo] = useState<StationOption | null>(() => byId(app.search?.query.to));
  const [leaveNow, setLeaveNow] = useState(true);
  const [when, setWhen] = useState(() => toLocalDateTimeValue(app.now()));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const serviceDates = app.status.timetable.serviceDates;
  const coverage = timetableCoverage(serviceDates);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (from === null || to === null) {
      setError('Choose both stations.');
      return;
    }
    if (from.id === to.id) {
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
          ? `The timetable on this phone covers ${coverage.label} only. Open Sprinter with a connection to download a new one.`
          : `The timetable on this phone covers ${coverage.label}. Choose a departure on one of those days.`,
      );
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await app.runSearch(from.id, to.id, departAfter);
      navigate({ name: 'results' });
    } catch {
      setError('Search failed. Try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="screen search-screen" aria-labelledby="search-title">
      <h2 id="search-title">Plan a journey</h2>
      <form className="search-form" onSubmit={(e) => void submit(e)} noValidate>
        <StationPicker label="From" stations={app.stations} value={from} onChange={setFrom} />
        <button
          type="button"
          className="button subtle swap"
          onClick={() => {
            setFrom(to);
            setTo(from);
          }}
        >
          Swap from and to
        </button>
        <StationPicker label="To" stations={app.stations} value={to} onChange={setTo} />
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
          {coverage !== null && <p className="sub">Timetable on this phone: {coverage.label}.</p>}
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
