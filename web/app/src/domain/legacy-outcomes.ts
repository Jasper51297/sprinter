/**
 * Outcomes an earlier app version kept on the phone (the IndexedDB `outcomes` store) move to the
 * server, into one account only: the one this phone's claim created (`legacyOwner` in the
 * phone's store), or the one whose owner chose "add them" (state.tsx). They move with one
 * `POST /api/outcomes` per record with its display names cleaned to the server's
 * limits, so the history list shows them as before. Posting an id the server already holds
 * replaces that record.
 *
 * 1. No old store, or an empty one: nothing to do.
 * 2. Each record the server's contract accepts (`acceptedRecord`) is posted, and deleted from the
 *    phone by its key once the server has answered. Records an earlier version still running in
 *    another tab writes meanwhile stay, and move at the next attempt.
 * 3. A record the server refuses (422), or one the check refuses before sending (for example an
 *    outcome logged on demo data, whose trip ids contain spaces), stays on the phone. The History
 *    screen offers to download or delete those.
 * 4. Any other failure (offline, signed out, server error, log full) stops the move. What was
 *    not posted yet stays on the phone, and the next attempt continues with it.
 *
 * The old store itself stays, empty: the database's version never changes (storage/db.ts).
 */
import { ApiFailure } from '../engine/http.ts';
import { t } from '../i18n/index.ts';
import type { Epoch, OutcomeLog } from '../engine/api.ts';
import type { LegacyEntry, Store } from '../storage/db.ts';
import { acceptedRecord, legacyDisplay } from './outcome.ts';

export type LegacyState =
  /** Not checked yet in this session. */
  | { readonly kind: 'pending' }
  /** The phone holds `count` outcomes, and the signed-in account is not the one they were
   * given to: they move only when the person chooses to add them to this account. */
  | { readonly kind: 'offer'; readonly count: number }
  /** Checked: nothing (left) to move, or the move finished. */
  | {
      readonly kind: 'done';
      /** Records the server now holds. */
      readonly moved: number;
      /** Records left on the phone because the server refuses them. */
      readonly kept: readonly LegacyEntry[];
    }
  /** The move stopped; `moved` records reached the server before it did. `error` says why
   * (`failureText`, in the active language when it is shown). */
  | { readonly kind: 'failed'; readonly moved: number; readonly error: unknown };

function field(stored: unknown, name: 'record' | 'display'): unknown {
  return typeof stored === 'object' && stored !== null && name in stored
    ? (stored as Record<string, unknown>)[name]
    : null;
}

export async function uploadLegacyOutcomes(deps: {
  readonly store: Store;
  readonly outcomes: OutcomeLog;
}): Promise<LegacyState> {
  const { store, outcomes } = deps;
  let entries: LegacyEntry[] | null;
  try {
    entries = await store.legacyOutcomes();
  } catch {
    return {
      kind: 'failed',
      moved: 0,
      error: new ApiFailure('server', () => t('history.legacy.readFailed')),
    };
  }
  let moved = 0;
  const kept: LegacyEntry[] = [];
  for (const entry of entries ?? []) {
    const record = acceptedRecord(field(entry.value, 'record'));
    if (record === null) {
      kept.push(entry);
      continue;
    }
    try {
      await outcomes.add({ record, display: legacyDisplay(field(entry.value, 'display')) });
    } catch (error) {
      if (error instanceof ApiFailure && error.kind === 'invalid') {
        kept.push(entry);
        continue;
      }
      return { kind: 'failed', moved, error };
    }
    try {
      await store.deleteLegacyOutcomes([entry.key]); // the server holds it now
    } catch {
      // Still on the phone: the next attempt posts it again, which replaces it on the server.
    }
    moved += 1;
  }
  return { kind: 'done', moved, kept };
}

/** How many outcomes the old store holds; 0 without one. */
export async function legacyCount(store: Store): Promise<number> {
  try {
    return (await store.legacyOutcomes())?.length ?? 0;
  } catch {
    return 0;
  }
}

/** Delete the records left on the phone (after you chose to). */
export async function discardLegacyOutcomes(
  store: Store,
  kept: readonly LegacyEntry[],
): Promise<void> {
  await store.deleteLegacyOutcomes(kept.map((entry) => entry.key));
}

/** The records left on the phone as an export file, to keep them outside the app. */
export function keptExport(kept: readonly LegacyEntry[], now: Epoch, appVersion: string): unknown {
  return {
    format_version: 1,
    exported_at: now,
    app_version: appVersion,
    records: kept.map((entry) => field(entry.value, 'record') ?? entry.value),
  };
}
