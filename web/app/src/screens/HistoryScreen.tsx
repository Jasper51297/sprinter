/**
 * Screen 5b: your logged outcomes, stored on your Sprinter server, a page at a time (newest
 * first; "Show older outcomes" while a page came back full), with JSON export and import
 * (through the server, only when you press them). Above the list, "Where you beat the model":
 * per station and platform pair your outcomes, how your time compared with the model's, and the
 * correction the server learned (`GET /api/calibration`). Also reports outcomes an earlier app
 * version kept on this phone and their upload, or asks whether to add them to this account.
 */
import { OUTCOME_LIMITS, type CalibrationView, type StoredOutcome } from '@sprinter/contracts';
import { useEffect, useState, type ChangeEvent } from 'react';
import { downloadJson } from '../download.ts';
import { calibrationPendingText, failureText } from '../engine/http.ts';
import { useCalibrationView } from '../calibration-view.ts';
import {
  correctionText,
  leftOutText,
  outcomesText,
  platformNameText,
  refusedText,
  tallyText,
  verdictOf,
  versusText,
} from '../domain/calibration.ts';
import { discardLegacyOutcomes, keptExport } from '../domain/legacy-outcomes.ts';
import { outcomeLabel } from '../domain/outcome.ts';
import { isProfileId, profileLabel } from '../domain/profiles.ts';
import { amsterdamDate, formatDateTime } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { useApp } from '../state.tsx';

const MIB = 1024 * 1024;

/** Outcomes an earlier version left on this phone: moved, refused, or (for an account they were
 * not given to) the question whether to add them. */
function LegacyOffer(props: { readonly count: number }) {
  const app = useApp();
  const [busy, setBusy] = useState(false);
  const name = app.user?.username ?? t('history.legacy.thisAccount');
  return (
    <div className="note legacy-offer" role="group" aria-label={t('history.legacy.group')}>
      <p>{t('history.legacy.offer', { count: props.count })}</p>
      <button
        type="button"
        className="button subtle"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void app.addLegacyOutcomes().finally(() => setBusy(false));
        }}
      >
        {t('history.legacy.add', { name })}
      </button>
    </div>
  );
}

function LegacyNotice() {
  const app = useApp();
  const legacy = app.legacy;
  if (legacy.kind === 'pending') {
    return null;
  }
  if (legacy.kind === 'offer') {
    return <LegacyOffer count={legacy.count} />;
  }
  const movedNote = (moved: number) =>
    moved > 0 && (
      <p className="note" role="status">
        {t('history.legacy.moved', { count: moved })}
      </p>
    );
  if (legacy.kind === 'failed') {
    return (
      <>
        {movedNote(legacy.moved)}
        <p className="note" role="status">
          {t(legacy.moved > 0 ? 'history.legacy.notAllUploaded' : 'history.legacy.notUploaded', {
            problem: failureText(legacy.error),
          })}
        </p>
      </>
    );
  }
  const { moved, kept } = legacy;
  return (
    <>
      {movedNote(moved)}
      {kept.length > 0 && (
        <div className="note legacy-kept" role="status">
          <p>{t('history.legacy.kept', { count: kept.length })}</p>
          <button
            type="button"
            className="button subtle"
            onClick={() =>
              downloadJson(
                keptExport(kept, app.now(), __APP_VERSION__),
                `sprinter-outcomes-not-uploaded-${amsterdamDate(app.now())}.json`,
              )
            }
          >
            {t('history.legacy.download')}
          </button>
          <button
            type="button"
            className="button subtle"
            onClick={() =>
              void discardLegacyOutcomes(app.store, kept).then(() =>
                app.setLegacy({ ...legacy, kept: [] }),
              )
            }
          >
            {t('history.legacy.delete')}
          </button>
        </div>
      )}
    </>
  );
}

function learningText(view: CalibrationView): string {
  if (view.refused) {
    return refusedText();
  }
  if (!view.settings.enabled) {
    return t('history.learning.off');
  }
  if (!view.inUse) {
    return t('history.learning.nothing');
  }
  return t('history.learning.inUse', { outcomes: outcomesText(view.effectiveOutcomes) });
}

/** "Where you beat the model": every station with outcomes, and its platform pairs. */
function BeatTheModel(props: {
  readonly view: CalibrationView | null;
  readonly error: string | null;
  readonly pending: boolean;
  readonly stationName: (complexId: string) => string;
}) {
  const { view, error } = props;
  return (
    <section className="beat-model" aria-labelledby="beat-title">
      <h3 id="beat-title">{t('history.beat.title')}</h3>
      {error !== null ? (
        <p className="note" role="status">
          {t('history.beat.error', { error })}
        </p>
      ) : view === null ? (
        <p role="status">
          {props.pending
            ? t('history.pending.updates', { pending: calibrationPendingText() })
            : t('history.loading')}
        </p>
      ) : (
        <>
          <p className="sub">
            {t('history.beat.intro')} {learningText(view)}
            {view.updating && ` ${t('history.beat.updating')}`}
          </p>
          {view.leftOut.length > 0 && (
            <ul className="sub">
              {view.leftOut.map((l) => (
                <li key={l.reason}>{leftOutText(l)}</li>
              ))}
            </ul>
          )}
          {view.stations.length === 0 ? (
            <p>{t('history.beat.none')}</p>
          ) : (
            <ul className="beat-list">
              {view.stations.map((s) => (
                <li key={s.complexId} className={`beat-${verdictOf(s.medianVsModelS)}`}>
                  <h4>{s.name ?? props.stationName(s.complexId)}</h4>
                  <p className="beat-verdict">{versusText(s.medianVsModelS, s.timed)}</p>
                  <p className="sub">{tallyText(s)}</p>
                  <ul className="pair-list">
                    {s.pairs.map((pair) => (
                      <li key={`${pair.fromPlatform.id}|${pair.toPlatform.id}`}>
                        <strong>
                          {platformNameText(pair.fromPlatform)} →{' '}
                          {platformNameText(pair.toPlatform)}
                        </strong>
                        <span>{versusText(pair.medianVsModelS, pair.timed)}</span>
                        <span className="sub">{tallyText(pair)}</span>
                        <span className="sub">
                          {t('history.beat.correction', {
                            value:
                              pair.corrections.length === 0
                                ? t('history.beat.noneYet')
                                : pair.corrections.map(correctionText).join('; '),
                          })}
                        </span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

export function HistoryScreen() {
  const app = useApp();
  const [items, setItems] = useState<StoredOutcome[] | null>(null);
  /** The latest page was full: older outcomes may follow. */
  const [more, setMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const outcomes = app.outcomes;
  const outcomesVersion = app.outcomesVersion;
  const calibration = useCalibrationView(outcomes, `${version}:${outcomesVersion}`);

  useEffect(() => {
    let cancelled = false;
    outcomes.list(0).then(
      (page) => {
        if (!cancelled) {
          setItems(page.items);
          setMore(page.more);
          setListError(null);
        }
      },
      (err: unknown) => {
        if (!cancelled) {
          setListError(failureText(err));
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [outcomes, version, outcomesVersion]);

  const showOlder = async (): Promise<void> => {
    if (items === null) {
      return;
    }
    setLoadingMore(true);
    try {
      const page = await outcomes.list(items.length);
      const seen = new Set(items.map((o) => o.record.id));
      setItems([...items, ...page.items.filter((o) => !seen.has(o.record.id))]);
      setMore(page.more);
      setMessage(null);
    } catch (err) {
      setMessage(t('history.list.olderFailed', { error: failureText(err) }));
    } finally {
      setLoadingMore(false);
    }
  };

  const stationName = (complexId: string): string =>
    app.server.stations.find((s) => s.id === complexId)?.name ?? complexId;
  /** The profile an outcome was logged with, by its name when it is one of the four. */
  const profileText = (id: string): string =>
    isProfileId(id) ? profileLabel(app.profiles[id]) : id;

  const exportJson = async (): Promise<void> => {
    setBusy(true);
    try {
      const file = await outcomes.exportAll();
      downloadJson(file, `sprinter-outcomes-${amsterdamDate(app.now())}.json`);
      setMessage(t('history.exported', { count: file.records.length }));
    } catch (err) {
      setMessage(t('history.notExported', { error: failureText(err) }));
    } finally {
      setBusy(false);
    }
  };

  const importFile = async (e: ChangeEvent<HTMLInputElement>): Promise<void> => {
    const input = e.currentTarget;
    const file = input.files?.[0];
    input.value = '';
    if (file === undefined) {
      return;
    }
    if (file.size > OUTCOME_LIMITS.importMaxBytes) {
      setMessage(t('history.importTooLarge', { mib: OUTCOME_LIMITS.importMaxBytes / MIB }));
      return;
    }
    const text = await file.text();
    try {
      JSON.parse(text);
    } catch {
      setMessage(t('history.importNotJson'));
      return;
    }
    setBusy(true);
    try {
      const { added, skipped } = await outcomes.importFile(text);
      const imported = t('history.imported', { count: added });
      setMessage(
        skipped === 0 ? imported : `${imported} ${t('history.importSkipped', { count: skipped })}`,
      );
      setVersion((v) => v + 1);
    } catch (err) {
      setMessage(t('history.notImported', { error: failureText(err) }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="screen history-screen" aria-labelledby="history-title">
      <h2 id="history-title">{t('history.title')}</h2>
      <p className="sub">{t('history.intro')}</p>
      <LegacyNotice />
      {listError === null && (
        <BeatTheModel
          view={calibration.view}
          error={calibration.error}
          pending={calibration.pending}
          stationName={stationName}
        />
      )}
      <h3>{t('history.list.title')}</h3>
      {listError !== null ? (
        <div className="server-problem">
          <p className="error" role="alert">
            {listError}
          </p>
          <button type="button" className="button subtle" onClick={() => setVersion((v) => v + 1)}>
            {t('common.tryAgain')}
          </button>
        </div>
      ) : items === null ? (
        <p>{t('history.loading')}</p>
      ) : items.length === 0 ? (
        <p>{t('history.list.empty')}</p>
      ) : (
        <ol className="history-list" aria-label={t('history.list.title')}>
          {items.map(({ record: r, display: d }) => (
            <li key={r.id}>
              <strong>
                {outcomeLabel(r.outcome)}
                {r.spare_s != null && ` ${t('history.list.spare', { s: r.spare_s })}`}
              </strong>
              <span>
                {d?.station ?? stationName(r.transfer.complex_id)}:{' '}
                {d?.fromPlatform ?? r.transfer.from_platform_id} →{' '}
                {d?.toPlatform ?? r.transfer.to_platform_id}
              </span>
              <span className="sub">
                {formatDateTime(r.at)} · {d === null ? r.transfer.inbound_trip_id : d.inbound} →{' '}
                {d === null ? r.transfer.onward_trip_id : d.onward} ·{' '}
                {t('history.list.slack', {
                  s: Math.round(r.predicted.available_s - r.predicted.needed_s),
                })}{' '}
                · {profileText(r.profile_id)}
              </span>
            </li>
          ))}
        </ol>
      )}
      {items !== null && more && (
        <div className="older">
          <p className="sub">{t('history.list.newest', { count: items.length })}</p>
          <button
            type="button"
            className="button subtle"
            disabled={loadingMore}
            onClick={() => void showOlder()}
          >
            {loadingMore ? t('history.loading') : t('history.list.older')}
          </button>
        </div>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
      <div className="bottom-actions">
        <button type="button" className="button" disabled={busy} onClick={() => void exportJson()}>
          {t('history.export')}
        </button>
        <label className="button file-button">
          {t('history.import')}
          <input
            type="file"
            accept=".json,application/json"
            className="visually-hidden"
            disabled={busy}
            onChange={(e) => void importFile(e)}
          />
        </label>
      </div>
    </section>
  );
}
