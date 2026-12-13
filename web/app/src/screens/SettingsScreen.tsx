/**
 * Screen 6b: device token, the server's data and engine status, learning from your outcomes,
 * app version, attribution. The device token is typed in once and stored on this phone only
 * (never in the app bundle); it goes with every request to your Sprinter server.
 */
import type {
  CalibrationSettings,
  CalibrationView,
  DatasetStatus,
  StatusView,
} from '@sprinter/contracts';
import { useEffect, useState, type FormEvent } from 'react';
import { failureText } from '../engine/http.ts';
import { outcomesText, speedLine } from '../domain/calibration.ts';
import { realtimeHeaderText } from '../domain/realtime.ts';
import { formatAge, formatDateTime } from '../domain/time.ts';
import { useApp } from '../state.tsx';

const TOKEN_PATTERN = /^[A-Za-z0-9._~+/=-]{16,256}$/;

const ENGINE_STATE: Readonly<Record<StatusView['engineState'], string>> = {
  ready: 'ready',
  'no-data': 'no timetable yet',
  loading: 'loading the timetable',
  'warming-up': 'starting',
  failed: 'the timetable could not be loaded',
};

function datasetLine(d: DatasetStatus, elapsedS: number): string {
  if (d.source === 'missing') {
    return 'none on the server';
  }
  if (d.builtAt === null) {
    return 'loaded (build time unknown)';
  }
  const age = d.ageS === null ? '' : ` (${formatAge(d.ageS + elapsedS)})`;
  return `built ${formatDateTime(d.builtAt)}${age}`;
}

const LEFT_OUT: Readonly<Record<CalibrationView['leftOut'][number]['reason'], string>> = {
  'before-reset': 'logged before the reset',
  'no-model': 'for platforms the current timetable has no path between',
  'platform-unknown': 'where live data named a platform the current timetable does not know',
};

function learningStatus(view: CalibrationView): string {
  if (!view.settings.enabled) {
    return 'Off: searches use the model as it is. What was learned is kept and shown below.';
  }
  if (!view.inUse) {
    return 'On. Nothing learned yet: log how your transfers went (History shows them).';
  }
  return (
    `On: searches use what was learned from ${view.outcomesUsed} of your ` +
    `${view.outcomes} outcomes (${outcomesText(view.effectiveOutcomes)} after ageing).`
  );
}

/** Learning from your outcomes: the switch, "reset learning" and what was learned. */
function Learning() {
  const app = useApp();
  const outcomes = app.outcomes;
  const [view, setView] = useState<CalibrationView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    outcomes.calibration().then(
      (v) => {
        if (!cancelled) {
          setView(v);
          setError(null);
        }
      },
      (err: unknown) => {
        if (!cancelled) {
          setError(failureText(err));
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [outcomes, version]);

  const save = async (settings: CalibrationSettings, done: string): Promise<void> => {
    setBusy(true);
    const previous = view?.settings;
    // Show the new setting at once: the server's next answer replaces it, a refusal undoes it.
    setView((v) => (v === null ? v : { ...v, settings }));
    try {
      await outcomes.setCalibrationSettings(settings);
      setMessage(done);
      setVersion((v) => v + 1);
    } catch (err) {
      setView((v) => (v === null || previous === undefined ? v : { ...v, settings: previous }));
      setMessage(`Not changed: ${failureText(err)}`);
    } finally {
      setBusy(false);
      setConfirmReset(false);
    }
  };

  if (error !== null) {
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  }
  if (view === null) {
    return <p role="status">Loading…</p>;
  }
  const { settings } = view;
  const factors = [view.overall, ...view.profiles.filter((p) => p.outcomes > 0)];
  return (
    <>
      <p role="status">{learningStatus(view)}</p>
      {view.updating && <p className="sub">Your server is learning from your latest changes.</p>}
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={settings.enabled}
          disabled={busy}
          onChange={(e) =>
            void save(
              { ...settings, enabled: e.target.checked },
              e.target.checked
                ? 'Learning on: searches will use what was learned.'
                : 'Learning off: searches will use the model as it is.',
            )
          }
        />
        <span>Plan with what was learned from my outcomes</span>
      </label>
      {view.outcomesUsed > 0 && (
        <>
          <h4>Your speed factors</h4>
          <ul className="sub">
            {factors.map((f) => (
              <li key={f.profileId ?? 'shared'}>{speedLine(f)}</li>
            ))}
          </ul>
          <p className="sub">
            The shared factor applies to profiles without outcomes of their own. Corrections per
            platform pair are listed in History.
          </p>
        </>
      )}
      {settings.learnFrom !== null && (
        <p className="sub">
          Learning from outcomes logged since {formatDateTime(settings.learnFrom)}.
        </p>
      )}
      {view.leftOut.length > 0 && (
        <ul className="sub">
          {view.leftOut.map((l) => (
            <li key={l.reason}>
              Not learned from: {l.outcomes} {l.outcomes === 1 ? 'outcome' : 'outcomes'}{' '}
              {LEFT_OUT[l.reason]}.
            </li>
          ))}
        </ul>
      )}
      {confirmReset ? (
        <div role="group" aria-label="Reset learning?" className="outcome-choices">
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() =>
              void save(
                { enabled: settings.enabled, learnFrom: app.now() },
                'Learning reset: only outcomes logged from now on count. Your outcomes are kept.',
              )
            }
          >
            Reset: learn only from new outcomes
          </button>
          <button type="button" className="button subtle" onClick={() => setConfirmReset(false)}>
            Cancel
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="button subtle"
          disabled={busy}
          onClick={() => setConfirmReset(true)}
        >
          Reset learning
        </button>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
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
  const { status, statusAt, error, loading } = app.server;
  const elapsed = statusAt === null ? 0 : Math.max(0, now - statusAt);
  return (
    <section className="screen settings-screen" aria-labelledby="settings-title">
      <h2 id="settings-title">Settings</h2>

      <section aria-labelledby="token-title">
        <h3 id="token-title">Device token</h3>
        <p className="sub">
          Sprinter plans your journeys on your own Sprinter server, which only answers phones that
          send your device token. It is stored on this phone only and sent with every request.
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
        <h3 id="data-title">Your Sprinter server</h3>
        {app.token === null ? (
          <p>Not connected: no device token.</p>
        ) : error !== null ? (
          <div className="server-problem">
            <p className="error" role="alert">
              {error}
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
        ) : status === null ? (
          <p role="status">Connecting…</p>
        ) : null}
        {status !== null && (
          <>
            <dl className="facts">
              <div>
                <dt>Routing engine</dt>
                <dd>{ENGINE_STATE[status.engineState]}</dd>
              </div>
              <div>
                <dt>Timetable</dt>
                <dd>{datasetLine(status.timetable, elapsed)}</dd>
              </div>
              <div>
                <dt>Delay history</dt>
                <dd>{datasetLine(status.delays, elapsed)}</dd>
              </div>
              <div>
                <dt>Station maps</dt>
                <dd>{status.stations.source === 'missing' ? 'none on the server' : 'loaded'}</dd>
              </div>
              <div>
                <dt>Live data</dt>
                <dd>{realtimeHeaderText(status.realtime, elapsed)}</dd>
              </div>
            </dl>
            <ul className="sub">
              {status.attribution.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
          </>
        )}
      </section>

      {app.token !== null && status !== null && (
        <section aria-labelledby="learning-title">
          <h3 id="learning-title">Learning from your outcomes</h3>
          <p className="sub">
            Your server learns your pace and a correction per platform pair from the outcomes you
            log. It trusts them slowly (a pair&apos;s correction is halfway after about 10
            outcomes), older ones count less (half after a year), and it stays within limits: your
            speed ×0.7–1.4, at most 30 s off a walk. Getting off, the ticket gates, the whistle and
            your reserve are never shortened.
          </p>
          <Learning />
        </section>
      )}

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
        <p className="sub">
          No analytics, no location, no third-party servers. Sprinter needs a connection to your
          server: without one it cannot search.
        </p>
      </section>
    </section>
  );
}
