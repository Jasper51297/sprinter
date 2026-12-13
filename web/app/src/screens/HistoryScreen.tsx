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
import { CALIBRATION_PENDING_TEXT, failureText } from '../engine/http.ts';
import { useCalibrationView } from '../calibration-view.ts';
import {
  correctionText,
  leftOutText,
  outcomesText,
  REFUSED_TEXT,
  platformNameText,
  tallyText,
  verdictOf,
  versusText,
} from '../domain/calibration.ts';
import { discardLegacyOutcomes, keptExport } from '../domain/legacy-outcomes.ts';
import { OUTCOME_LABEL } from '../domain/outcome.ts';
import { amsterdamDate, formatDateTime } from '../domain/time.ts';
import { useApp } from '../state.tsx';

const MIB = 1024 * 1024;

/** Outcomes an earlier version left on this phone: moved, refused, or (for an account they were
 * not given to) the question whether to add them. */
function LegacyOffer(props: { readonly count: number }) {
  const app = useApp();
  const [busy, setBusy] = useState(false);
  const name = app.user?.username ?? 'this account';
  return (
    <div className="note legacy-offer" role="group" aria-label="Outcomes on this phone">
      <p>
        This phone holds {props.count} outcome(s) logged by an earlier version of Sprinter, before
        accounts. They may be someone else&apos;s. Nothing is sent unless you choose to.
      </p>
      <button
        type="button"
        className="button subtle"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void app.addLegacyOutcomes().finally(() => setBusy(false));
        }}
      >
        Add them to {name}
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
        Moved {moved} outcome(s) logged on this phone by an earlier version of Sprinter to your
        server.
      </p>
    );
  if (legacy.kind === 'failed') {
    return (
      <>
        {movedNote(legacy.moved)}
        <p className="note" role="status">
          Outcomes logged on this phone by an earlier version of Sprinter are not
          {legacy.moved > 0 ? ' all' : ''} uploaded yet: {legacy.message} Sprinter tries again when
          it next reaches your server.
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
          <p>
            {kept.length} outcome(s) logged on this phone by an earlier version of Sprinter cannot
            be uploaded: your server does not accept their format (outcomes logged on demo data, for
            example). They stay on this phone until you delete them.
          </p>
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
            Download them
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
            Delete them from this phone
          </button>
        </div>
      )}
    </>
  );
}

function learningText(view: CalibrationView): string {
  if (view.refused) {
    return REFUSED_TEXT;
  }
  if (!view.settings.enabled) {
    return 'Learning is off (Settings): searches use the model as it is.';
  }
  if (!view.inUse) {
    return 'Nothing learned yet: searches use the model as it is.';
  }
  return `Searches use what your server learned from ${outcomesText(view.effectiveOutcomes)}.`;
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
      <h3 id="beat-title">Where you beat the model</h3>
      {error !== null ? (
        <p className="note" role="status">
          The summary could not be loaded: {error}
        </p>
      ) : view === null ? (
        <p role="status">
          {props.pending ? `${CALIBRATION_PENDING_TEXT} This updates by itself.` : 'Loading…'}
        </p>
      ) : (
        <>
          <p className="sub">
            Your time on your feet (getting off to the doors) against the model&apos;s, from the
            outcomes where you noted seconds. {learningText(view)}
            {view.updating && ' Your server is learning from your latest changes.'}
          </p>
          {view.leftOut.length > 0 && (
            <ul className="sub">
              {view.leftOut.map((l) => (
                <li key={l.reason}>{leftOutText(l)}</li>
              ))}
            </ul>
          )}
          {view.stations.length === 0 ? (
            <p>No outcomes yet.</p>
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
                          Learned correction:{' '}
                          {pair.corrections.length === 0
                            ? 'none yet'
                            : pair.corrections.map(correctionText).join('; ')}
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
      setMessage(`Older outcomes not loaded: ${failureText(err)}`);
    } finally {
      setLoadingMore(false);
    }
  };

  const stationName = (complexId: string): string =>
    app.server.stations.find((s) => s.id === complexId)?.name ?? complexId;

  const exportJson = async (): Promise<void> => {
    setBusy(true);
    try {
      const file = await outcomes.exportAll();
      downloadJson(file, `sprinter-outcomes-${amsterdamDate(app.now())}.json`);
      setMessage(`Exported ${file.records.length} record(s).`);
    } catch (err) {
      setMessage(`Not exported: ${failureText(err)}`);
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
      setMessage(
        `Not imported: the file is larger than ${OUTCOME_LIMITS.importMaxBytes / MIB} MiB, the most your server accepts.`,
      );
      return;
    }
    const text = await file.text();
    try {
      JSON.parse(text);
    } catch {
      setMessage('Not imported: the file is not JSON.');
      return;
    }
    setBusy(true);
    try {
      const { added, skipped } = await outcomes.importFile(text);
      setMessage(`Imported ${added} record(s); ${skipped} were already on your server.`);
      setVersion((v) => v + 1);
    } catch (err) {
      setMessage(`Not imported: ${failureText(err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="screen history-screen" aria-labelledby="history-title">
      <h2 id="history-title">History</h2>
      <p className="sub">Your logged transfers, stored on your Sprinter server.</p>
      <LegacyNotice />
      {listError === null && (
        <BeatTheModel
          view={calibration.view}
          error={calibration.error}
          pending={calibration.pending}
          stationName={stationName}
        />
      )}
      <h3>Your outcomes</h3>
      {listError !== null ? (
        <div className="server-problem">
          <p className="error" role="alert">
            {listError}
          </p>
          <button type="button" className="button subtle" onClick={() => setVersion((v) => v + 1)}>
            Try again
          </button>
        </div>
      ) : items === null ? (
        <p>Loading…</p>
      ) : items.length === 0 ? (
        <p>Nothing logged yet. Use “Log outcome” after a transfer.</p>
      ) : (
        <ol className="history-list" aria-label="Your outcomes">
          {items.map(({ record: r, display: d }) => (
            <li key={r.id}>
              <strong>
                {OUTCOME_LABEL[r.outcome]}
                {r.spare_s != null && ` (${r.spare_s} s)`}
              </strong>
              <span>
                {d?.station ?? stationName(r.transfer.complex_id)}:{' '}
                {d?.fromPlatform ?? r.transfer.from_platform_id} →{' '}
                {d?.toPlatform ?? r.transfer.to_platform_id}
              </span>
              <span className="sub">
                {formatDateTime(r.at)} · {d === null ? r.transfer.inbound_trip_id : d.inbound} →{' '}
                {d === null ? r.transfer.onward_trip_id : d.onward} · predicted slack{' '}
                {Math.round(r.predicted.available_s - r.predicted.needed_s)} s · {r.profile_id}
              </span>
            </li>
          ))}
        </ol>
      )}
      {items !== null && more && (
        <div className="older">
          <p className="sub">Showing your newest {items.length} outcomes.</p>
          <button
            type="button"
            className="button subtle"
            disabled={loadingMore}
            onClick={() => void showOlder()}
          >
            {loadingMore ? 'Loading…' : 'Show older outcomes'}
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
          Export JSON
        </button>
        <label className="button file-button">
          Import JSON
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
