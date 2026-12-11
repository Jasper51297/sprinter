/** Screen 5b: your logged outcomes, with JSON export and import (only when you press them). */
import { useEffect, useState, type ChangeEvent } from 'react';
import { downloadJson } from '../download.ts';
import {
  buildOutcomeExport,
  MAX_IMPORT_BYTES,
  OUTCOME_LABEL,
  parseOutcomeExport,
  type StoredOutcome,
} from '../domain/outcome.ts';
import { amsterdamDate, formatDateTime } from '../domain/time.ts';
import { useApp } from '../state.tsx';

export function HistoryScreen() {
  const app = useApp();
  const [items, setItems] = useState<StoredOutcome[] | null>(null);
  const [version, setVersion] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const store = app.store;

  useEffect(() => {
    let cancelled = false;
    void store.listOutcomes().then((list) => {
      if (!cancelled) {
        setItems(list);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [store, version]);

  const exportJson = async (): Promise<void> => {
    const list = await store.listOutcomes();
    const now = app.now();
    const data = buildOutcomeExport(
      list.map((o) => o.record),
      now,
      __APP_VERSION__,
    );
    downloadJson(data, `sprinter-outcomes-${amsterdamDate(now)}.json`);
    setMessage(`Exported ${list.length} record(s).`);
  };

  const importFile = async (e: ChangeEvent<HTMLInputElement>): Promise<void> => {
    const input = e.currentTarget;
    const file = input.files?.[0];
    input.value = '';
    if (file === undefined) {
      return;
    }
    if (file.size > MAX_IMPORT_BYTES) {
      setMessage('Not imported: the file is too large.');
      return;
    }
    let data: unknown;
    try {
      data = JSON.parse(await file.text());
    } catch {
      setMessage('Not imported: the file is not JSON.');
      return;
    }
    const parsed = parseOutcomeExport(data);
    if (!parsed.ok) {
      setMessage(`Not imported: ${parsed.error}.`);
      return;
    }
    const { added, skipped } = await store.importOutcomes(parsed.value.records);
    setMessage(`Imported ${added} record(s); ${skipped} were already here.`);
    setVersion((v) => v + 1);
  };

  return (
    <section className="screen history-screen" aria-labelledby="history-title">
      <h2 id="history-title">History</h2>
      <p className="sub">Your logged transfers. They stay on this phone.</p>
      {items === null ? (
        <p>Loading…</p>
      ) : items.length === 0 ? (
        <p>Nothing logged yet. Use “Log outcome” after a transfer.</p>
      ) : (
        <ol className="history-list">
          {items.map(({ record: r, display: d }) => (
            <li key={r.id}>
              <strong>
                {OUTCOME_LABEL[r.outcome]}
                {r.spare_s != null && ` (${r.spare_s} s)`}
              </strong>
              <span>
                {d?.station ?? r.transfer.complex_id}:{' '}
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
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
      <div className="bottom-actions">
        <button type="button" className="button" onClick={() => void exportJson()}>
          Export JSON
        </button>
        <label className="button file-button">
          Import JSON
          <input
            type="file"
            accept=".json,application/json"
            className="visually-hidden"
            onChange={(e) => void importFile(e)}
          />
        </label>
      </div>
    </section>
  );
}
