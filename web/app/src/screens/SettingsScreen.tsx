/**
 * Screen 6b: your account (links to the account and admin screens and the privacy notice), the
 * app's language, the modes of transport searches use (decision D34), the server's data and
 * engine status, learning from your outcomes, app version, attribution.
 */
import type {
  CalibrationSettings,
  CalibrationView,
  DatasetStatus,
  Mode,
  StatusView,
} from '@sprinter/contracts';
import { useState } from 'react';
import { useCalibrationView } from '../calibration-view.ts';
import { calibrationPendingText, failureText } from '../engine/http.ts';
import { leftOutText, outcomesText, refusedText, speedLine } from '../domain/calibration.ts';
import { MODE_ORDER, modeText } from '../domain/present.ts';
import { realtimeHeaderText } from '../domain/realtime.ts';
import { formatAge, formatDateTime } from '../domain/time.ts';
import {
  deviceLocale,
  saveLanguage,
  t,
  type Key,
  type LanguageChoice,
  type Locale,
} from '../i18n/index.ts';
import { useLanguageChoice } from '../i18n/react.tsx';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

const ENGINE_STATE = {
  ready: 'settings.engine.ready',
  'no-data': 'settings.engine.noData',
  loading: 'settings.engine.loading',
  'warming-up': 'settings.engine.warmingUp',
  failed: 'settings.engine.failed',
} as const satisfies Record<StatusView['engineState'], Key>;

/** Each language's name, written in that language ('Nederlands', 'English'). */
const LANGUAGE_NAME = {
  nl: 'settings.language.nl',
  en: 'settings.language.en',
} as const satisfies Record<Locale, Key>;

function datasetLine(d: DatasetStatus, elapsedS: number): string {
  if (d.source === 'missing') {
    return t('settings.dataset.none');
  }
  if (d.builtAt === null) {
    return t('settings.dataset.buildUnknown');
  }
  const at = formatDateTime(d.builtAt);
  return d.ageS === null
    ? t('settings.dataset.built', { at })
    : t('settings.dataset.builtAge', { at, age: formatAge(d.ageS + elapsedS) });
}

function learningStatus(view: CalibrationView): string {
  if (view.refused) {
    return t('settings.learning.refused', { refused: refusedText() });
  }
  if (!view.settings.enabled) {
    return t('settings.learning.off');
  }
  if (!view.inUse) {
    return t('settings.learning.nothing');
  }
  return t('settings.learning.inUse', {
    used: view.outcomesUsed,
    count: view.outcomes,
    effective: outcomesText(view.effectiveOutcomes),
  });
}

/** What a change of the learning setting said: done (which), or why it failed. Kept as data and
 * written when drawn, so it follows a change of language. */
type Said =
  | {
      readonly kind: 'done';
      readonly key:
        'settings.learning.on' | 'settings.learning.offDone' | 'settings.learning.resetDone';
    }
  | { readonly kind: 'failed'; readonly error: unknown };

function saidText(said: Said): string {
  return said.kind === 'done'
    ? t(said.key)
    : t('settings.learning.notChanged', { error: failureText(said.error) });
}

/** The app's language: the device's, or one chosen here (kept on this phone). */
function Language() {
  const app = useApp();
  const choice = useLanguageChoice();
  const [notKept, setNotKept] = useState(false);
  const choose = (next: LanguageChoice): void => {
    setNotKept(false);
    // Applies at once; only keeping it for the next start can fail.
    saveLanguage(app.store, next).catch(() => setNotKept(true));
  };
  const options: readonly { value: LanguageChoice; label: string; lang?: Locale }[] = [
    {
      value: 'auto',
      label: t('settings.language.auto', { language: t(LANGUAGE_NAME[deviceLocale()]) }),
    },
    { value: 'nl', label: t(LANGUAGE_NAME.nl), lang: 'nl' },
    { value: 'en', label: t(LANGUAGE_NAME.en), lang: 'en' },
  ];
  return (
    <section aria-labelledby="language-title">
      <h3 id="language-title">{t('settings.language.title')}</h3>
      <fieldset aria-labelledby="language-title">
        {options.map((o) => (
          <label key={o.value} className="radio">
            <input
              type="radio"
              name="language"
              value={o.value}
              checked={choice === o.value}
              onChange={() => choose(o.value)}
            />
            <span lang={o.lang}>{o.label}</span>
          </label>
        ))}
      </fieldset>
      {notKept && (
        <p className="error" role="alert">
          {t('settings.language.notKept')}
        </p>
      )}
    </section>
  );
}

/**
 * The modes searches use (decision D34): one switch per mode of the server's timetable, all on
 * until the account turns one off; the last one on cannot be turned off. The choice is stored
 * with the account; a switch shows its new state at once and goes back when storing fails.
 */
function Modes() {
  const app = useApp();
  /** The modes on while a change is being stored; null otherwise. */
  const [pending, setPending] = useState<readonly Mode[] | null>(null);
  /** Why the latest change was not stored (the error itself). */
  const [failure, setFailure] = useState<unknown>(null);
  const modes = MODE_ORDER.filter((m) => app.server.status?.timetable.modes.includes(m) === true);
  if (modes.length === 0) {
    return null;
  }
  const on = pending ?? app.chosenModes;
  const busy = pending !== null;
  const change = async (mode: Mode, checked: boolean): Promise<void> => {
    const next = checked ? [...on, mode] : on.filter((m) => m !== mode);
    // The timetable's modes not switched on, and any mode left out that it does not hold.
    const excluded = [
      ...modes.filter((m) => !next.includes(m)),
      ...app.excludedModes.filter((m) => !modes.includes(m)),
    ].sort();
    setPending(next);
    setFailure(null);
    try {
      await app.setExcludedModes(excluded);
    } catch (e) {
      setFailure(e);
    } finally {
      setPending(null);
    }
  };
  return (
    <section aria-labelledby="modes-title">
      <h3 id="modes-title">{t('settings.modes.title')}</h3>
      <p className="sub">{t('settings.modes.about')}</p>
      <fieldset aria-labelledby="modes-title">
        {modes.map((m) => {
          const checked = on.includes(m);
          return (
            <label key={m} className="field checkbox">
              <input
                type="checkbox"
                checked={checked}
                disabled={busy || (checked && on.length === 1)}
                onChange={(e) => void change(m, e.target.checked)}
              />
              <span>{modeText(m)}</span>
            </label>
          );
        })}
      </fieldset>
      {on.length === 1 && <p className="sub">{t('settings.modes.lastOne')}</p>}
      {failure !== null && (
        <p className="error" role="alert">
          {t('settings.modes.notSaved', { reason: failureText(failure) })}
        </p>
      )}
    </section>
  );
}

/** Learning from your outcomes: the switch, "reset learning" and what was learned. */
function Learning() {
  const app = useApp();
  const outcomes = app.outcomes;
  const [said, setSaid] = useState<Said | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [version, setVersion] = useState(0);
  const { view, error, pending, setView } = useCalibrationView(outcomes, version);

  const save = async (
    settings: CalibrationSettings,
    done: Extract<Said, { kind: 'done' }>['key'],
  ): Promise<void> => {
    setBusy(true);
    const previous = view?.settings;
    // Show the new setting at once: the server's next answer replaces it, a refusal undoes it.
    setView((v) => (v === null ? v : { ...v, settings }));
    try {
      await outcomes.setCalibrationSettings(settings);
      setSaid({ kind: 'done', key: done });
      setVersion((v) => v + 1);
    } catch (err) {
      setView((v) => (v === null || previous === undefined ? v : { ...v, settings: previous }));
      setSaid({ kind: 'failed', error: err });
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
    return (
      <p role="status">
        {pending
          ? t('history.pending.updates', { pending: calibrationPendingText() })
          : t('settings.learning.loading')}
      </p>
    );
  }
  const { settings } = view;
  const factors = [view.overall, ...view.profiles.filter((p) => p.outcomes > 0)];
  return (
    <>
      <p role="status">{learningStatus(view)}</p>
      {view.updating && <p className="sub">{t('settings.learning.updating')}</p>}
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={settings.enabled}
          disabled={busy}
          onChange={(e) =>
            void save(
              { ...settings, enabled: e.target.checked },
              e.target.checked ? 'settings.learning.on' : 'settings.learning.offDone',
            )
          }
        />
        <span>{t('settings.learning.switch')}</span>
      </label>
      {view.outcomesUsed > 0 && (
        <>
          <h4>{t('settings.learning.factors')}</h4>
          <ul className="sub">
            {factors.map((f) => (
              <li key={f.profileId ?? 'shared'}>{speedLine(f)}</li>
            ))}
          </ul>
          <p className="sub">{t('settings.learning.factorsNote')}</p>
        </>
      )}
      {settings.learnFrom !== null && (
        <p className="sub">
          {t('settings.learning.since', { at: formatDateTime(settings.learnFrom) })}
        </p>
      )}
      {view.leftOut.length > 0 && (
        <ul className="sub">
          {view.leftOut.map((l) => (
            <li key={l.reason}>{leftOutText(l)}</li>
          ))}
        </ul>
      )}
      {confirmReset ? (
        <div
          role="group"
          aria-label={t('settings.learning.resetGroup')}
          className="outcome-choices"
        >
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() =>
              void save(
                { enabled: settings.enabled, learnFrom: app.now() },
                'settings.learning.resetDone',
              )
            }
          >
            {t('settings.learning.resetConfirm')}
          </button>
          <button type="button" className="button subtle" onClick={() => setConfirmReset(false)}>
            {t('common.cancel')}
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="button subtle"
          disabled={busy}
          onClick={() => setConfirmReset(true)}
        >
          {t('settings.learning.reset')}
        </button>
      )}
      {said !== null && (
        <p className="note" role="status">
          {saidText(said)}
        </p>
      )}
    </>
  );
}

export function SettingsScreen(props: {
  readonly updateReady: boolean;
  readonly onUpdate: () => void;
  /** Opens the first-run walkthrough again. */
  readonly onIntroduction?: () => void;
}) {
  const app = useApp();
  const now = app.now();
  const { status, statusAt, error, loading } = app.server;
  const elapsed = statusAt === null ? 0 : Math.max(0, now - statusAt);
  return (
    <section className="screen settings-screen" aria-labelledby="settings-title">
      <h2 id="settings-title">{t('settings.title')}</h2>

      <section aria-labelledby="account-section-title">
        <h3 id="account-section-title">{t('settings.account.title')}</h3>
        <p role="status">
          {app.user === null
            ? t('settings.account.notConnected')
            : t(
                app.user.role === 'admin'
                  ? 'settings.account.signedInAdmin'
                  : 'settings.account.signedIn',
                { username: app.user.username },
              )}
        </p>
        <ul className="link-list">
          <li>
            <a href={href({ name: 'account' })}>{t('settings.account.link')}</a>
          </li>
          {app.user?.role === 'admin' && (
            <li>
              <a href={href({ name: 'admin' })}>{t('settings.account.admin')}</a>
            </li>
          )}
          <li>
            <a href={href({ name: 'privacy' })}>{t('settings.account.privacy')}</a>
          </li>
        </ul>
      </section>

      <Language />

      <Modes />

      {props.onIntroduction !== undefined && (
        <p>
          <button type="button" className="button subtle" onClick={props.onIntroduction}>
            {t('intro.reopen')}
          </button>
        </p>
      )}

      <section aria-labelledby="data-title">
        <h3 id="data-title">{t('settings.server.title')}</h3>
        {error !== null ? (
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
              {loading ? t('common.trying') : t('common.tryAgain')}
            </button>
          </div>
        ) : status === null ? (
          <p role="status">{t('settings.server.connecting')}</p>
        ) : null}
        {status !== null && (
          <>
            <dl className="facts">
              <div>
                <dt>{t('settings.server.engine')}</dt>
                <dd>{t(ENGINE_STATE[status.engineState])}</dd>
              </div>
              <div>
                <dt>{t('settings.server.timetable')}</dt>
                <dd>{datasetLine(status.timetable, elapsed)}</dd>
              </div>
              <div>
                <dt>{t('settings.server.delays')}</dt>
                <dd>{datasetLine(status.delays, elapsed)}</dd>
              </div>
              <div>
                <dt>{t('settings.server.maps')}</dt>
                <dd>
                  {status.stations.source === 'missing'
                    ? t('settings.dataset.none')
                    : t('settings.dataset.loaded')}
                </dd>
              </div>
              <div>
                <dt>{t('settings.server.live')}</dt>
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

      {status !== null && (
        <section aria-labelledby="learning-title">
          <h3 id="learning-title">{t('settings.learning.title')}</h3>
          <p className="sub">{t('settings.learning.about')}</p>
          <Learning />
        </section>
      )}

      <section aria-labelledby="app-title">
        <h3 id="app-title">{t('settings.app.title')}</h3>
        <p>{t('settings.app.version', { version: __APP_VERSION__ })}</p>
        {props.updateReady ? (
          <button type="button" className="button primary" onClick={props.onUpdate}>
            {t('settings.app.install')}
          </button>
        ) : (
          <p className="sub">{t('settings.app.upToDate')}</p>
        )}
        <p className="sub">{t('settings.app.privacy')}</p>
      </section>
    </section>
  );
}
