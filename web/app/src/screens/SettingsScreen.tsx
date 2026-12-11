/**
 * Screen 6b: device token, data status, app version, attribution.
 * The device token is typed in once and stored on this phone only (never in the app bundle).
 */
import { useState, type FormEvent } from 'react';
import type { DatasetStatus } from '../engine/api.ts';
import { formatAge, formatDateTime } from '../domain/time.ts';
import { useApp } from '../state.tsx';

const TOKEN_PATTERN = /^[A-Za-z0-9._~+/=-]{16,256}$/;

function datasetLine(d: DatasetStatus, now: number): string {
  if (d.source === 'missing') {
    return 'not downloaded yet';
  }
  const built =
    d.builtAt === null
      ? 'build time unknown'
      : `built ${formatDateTime(d.builtAt)} (${formatAge(now - d.builtAt)})`;
  const where = { demo: 'demo data', network: 'downloaded', cache: 'offline copy' }[d.source];
  return `${built}, ${where}`;
}

export function SettingsScreen(props: {
  readonly updateReady: boolean;
  readonly onUpdate: () => void;
}) {
  const app = useApp();
  const [token, setToken] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const now = app.now();
  const save = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const value = token.trim();
    if (!TOKEN_PATTERN.test(value)) {
      setMessage('That does not look like a device token (16–256 letters, digits or -._~+/=).');
      return;
    }
    await app.saveToken(value);
    setToken('');
    setMessage('Device token saved on this phone.');
  };
  const s = app.status;
  return (
    <section className="screen settings-screen" aria-labelledby="settings-title">
      <h2 id="settings-title">Settings</h2>

      <section aria-labelledby="token-title">
        <h3 id="token-title">Device token</h3>
        <p className="sub">
          Live mode asks the Sprinter server for train positions. The server only answers phones
          that send your device token. It is stored on this phone only.
        </p>
        <p role="status">{app.token === null ? 'No token saved.' : 'A device token is saved.'}</p>
        <form className="token-form" onSubmit={(e) => void save(e)} noValidate>
          <label className="field">
            <span>{app.token === null ? 'Device token' : 'Replace device token'}</span>
            <input
              type="password"
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </label>
          <button type="submit" className="button primary">
            Save token
          </button>
          {app.token !== null && (
            <button
              type="button"
              className="button subtle"
              onClick={() => {
                void app.saveToken(null);
                setMessage('Device token removed from this phone.');
              }}
            >
              Remove token
            </button>
          )}
        </form>
        {message !== null && <p className="note">{message}</p>}
      </section>

      <section aria-labelledby="data-title">
        <h3 id="data-title">Data on this phone</h3>
        {s.demo && (
          <p className="data-age demo">
            <strong>Demo data</strong>: the real engine is not connected yet. Nothing shown is a
            real timetable.
          </p>
        )}
        <dl className="facts">
          <div>
            <dt>Timetable</dt>
            <dd>{datasetLine(s.timetable, now)}</dd>
          </div>
          <div>
            <dt>Delay history</dt>
            <dd>{datasetLine(s.delays, now)}</dd>
          </div>
          <div>
            <dt>Station maps</dt>
            <dd>{datasetLine(s.stations, now)}</dd>
          </div>
        </dl>
        <ul className="sub">
          {s.attribution.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="app-title">
        <h3 id="app-title">App</h3>
        <p>Version {__APP_VERSION__}.</p>
        {props.updateReady ? (
          <button type="button" className="button primary" onClick={props.onUpdate}>
            Install the new version (reloads)
          </button>
        ) : (
          <p className="sub">Up to date.</p>
        )}
        <p className="sub">No analytics, no location, no third-party servers.</p>
      </section>
    </section>
  );
}
