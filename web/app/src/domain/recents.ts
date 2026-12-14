/**
 * Recent stations: the stations of your latest searches, newest first, at most 8. They are kept
 * on the phone only (IndexedDB key `recentStations`), with the id of the account they belong to,
 * and shown to that account only. Signing out removes them, as it removes the latest search.
 */
import type { Store } from '../storage/db.ts';

export const MAX_RECENT = 8;

interface SavedRecents {
  readonly accountId: string;
  readonly ids: readonly string[];
}

/** The recent station ids of `accountId`; anything else stored is ignored. */
export function recentsOf(value: unknown, accountId: string | null): string[] {
  if (typeof value !== 'object' || value === null || accountId === null) {
    return [];
  }
  const saved = value as Partial<Record<keyof SavedRecents, unknown>>;
  if (saved.accountId !== accountId || !Array.isArray(saved.ids)) {
    return [];
  }
  return saved.ids
    .filter((id): id is string => typeof id === 'string' && id.length <= 200)
    .slice(0, MAX_RECENT);
}

/** `ids` with the stations of a new search in front (from, then to), without repeats. */
export function withSearch(ids: readonly string[], from: string, to: string): string[] {
  const front = from === to ? [from] : [from, to];
  return [...front, ...ids.filter((id) => !front.includes(id))].slice(0, MAX_RECENT);
}

export async function loadRecents(store: Store, accountId: string | null): Promise<string[]> {
  return recentsOf(await store.get('recentStations'), accountId);
}

export async function saveRecents(
  store: Store,
  accountId: string,
  ids: readonly string[],
): Promise<void> {
  await store.set('recentStations', { accountId, ids } satisfies SavedRecents);
}
