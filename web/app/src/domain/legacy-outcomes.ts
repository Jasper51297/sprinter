/**
 * Outcomes an earlier app version kept on the phone (the IndexedDB `outcomes` store) move to the
 * server once, as an import (`POST /api/outcomes/import`, which adds only ids it does not have,
 * so a repeated upload adds nothing).
 *
 * 1. No old store: nothing to do. An empty old store is deleted.
 * 2. The records the server's contract accepts (`acceptedRecord`) are uploaded in one import.
 *    The server keeps no display names for imported records.
 * 3. Only after the server confirms the import are they deleted from the phone; the store itself
 *    is deleted when nothing is left in it.
 * 4. Records the server would refuse (for example outcomes logged on demo data, whose trip ids
 *    contain spaces) stay on the phone. The History screen offers to download or delete them.
 *
 * When the upload fails (offline, token refused, server error), everything stays on the phone
 * and the next start of the app tries again.
 */
import type { OutcomeRecord } from '@sprinter/contracts';
import type { Epoch, OutcomeLog } from '../engine/api.ts';
import { failureText } from '../engine/http.ts';
import type { Store } from '../storage/db.ts';
import { acceptedRecord, buildOutcomeExport } from './outcome.ts';

export type LegacyState =
  /** Not checked yet in this session. */
  | { readonly kind: 'pending' }
  /** Checked: nothing (left) to upload, or the upload finished. */
  | {
      readonly kind: 'done';
      /** Records the server added, and those it already had (0 and 0 without old records). */
      readonly added: number;
      readonly skipped: number;
      /** Records left on the phone because the server would refuse them. */
      readonly kept: readonly unknown[];
    }
  | { readonly kind: 'failed'; readonly message: string };

function recordOf(stored: unknown): unknown {
  return typeof stored === 'object' && stored !== null && 'record' in stored
    ? (stored as { record: unknown }).record
    : stored;
}

export async function uploadLegacyOutcomes(deps: {
  readonly store: Store;
  readonly outcomes: OutcomeLog;
  readonly now: Epoch;
  readonly appVersion: string;
}): Promise<LegacyState> {
  const { store, outcomes } = deps;
  let stored: unknown[] | null;
  try {
    stored = await store.legacyOutcomes();
  } catch {
    return { kind: 'failed', message: 'Sprinter could not read the outcomes on this phone.' };
  }
  if (stored === null) {
    return { kind: 'done', added: 0, skipped: 0, kept: [] };
  }
  const accepted: OutcomeRecord[] = [];
  const kept: unknown[] = [];
  for (const item of stored) {
    const record = acceptedRecord(recordOf(item));
    if (record === null) {
      kept.push(recordOf(item));
    } else {
      accepted.push(record);
    }
  }
  let added = 0;
  let skipped = 0;
  if (accepted.length > 0) {
    try {
      const file = buildOutcomeExport(accepted, deps.now, deps.appVersion);
      ({ added, skipped } = await outcomes.importFile(JSON.stringify(file)));
    } catch (error) {
      return { kind: 'failed', message: failureText(error) };
    }
  }
  try {
    // The server has them now: only then are they removed from the phone.
    await store.deleteLegacyOutcomes(accepted.map((r) => r.id));
    if (kept.length === 0) {
      await store.dropLegacyOutcomes();
    }
  } catch {
    // Uploaded, but still on the phone: the next start uploads them again and the server
    // skips the ids it has.
  }
  return { kind: 'done', added, skipped, kept };
}

/**
 * Delete what is left of the old store (after you chose to). Everything the server accepts was
 * uploaded before the History screen offers this, so only the refused records are lost.
 */
export async function discardLegacyOutcomes(store: Store): Promise<void> {
  await store.dropLegacyOutcomes();
}

/** The records left on the phone as an export file, to keep them outside the app. */
export function keptExport(kept: readonly unknown[], now: Epoch, appVersion: string): unknown {
  return {
    format_version: 1,
    exported_at: now,
    app_version: appVersion,
    records: [...kept],
  };
}
