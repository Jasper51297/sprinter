/**
 * What Sprinter keeps on the phone, in IndexedDB (database `sprinter`), store `kv`:
 *
 * - `profiles`, `activeProfile`: your edited mobility profiles and the one searches use;
 * - `deviceToken`: the token the server asks for (never part of the app's code);
 * - `lastSearch`: the latest search result, so results and live mode survive a restart.
 *
 * Outcomes live on the server. An `outcomes` store left by an earlier app version holds outcomes
 * logged on the phone: `legacyOutcomes` reads it, and after the server has confirmed it holds
 * them (`domain/legacy-outcomes.ts`), `dropLegacyOutcomes` deletes the store with a database
 * version upgrade. The connection is reopened for that; requests that started before it finish
 * on the old connection, later ones use the new one. When another tab upgrades the database,
 * this connection closes and the next request reopens it.
 *
 * Every write resolves only after its transaction has committed (`tx.done`), so "saved" on
 * screen means saved on the phone.
 */
import { openDB, type DBSchema, type IDBPDatabase } from 'idb';

interface SprinterSchema extends DBSchema {
  kv: { key: string; value: unknown };
  /** Only in databases created by an earlier app version. */
  outcomes: { key: string; value: unknown };
}

export type KvKey = 'profiles' | 'activeProfile' | 'deviceToken' | 'lastSearch';

export interface Store {
  get(key: KvKey): Promise<unknown>;
  set(key: KvKey, value: unknown): Promise<void>;
  remove(key: KvKey): Promise<void>;
  /** The records in the old `outcomes` store, as stored; null when there is no such store. */
  legacyOutcomes(): Promise<unknown[] | null>;
  /** Delete these records (by `record.id`) from the old store. */
  deleteLegacyOutcomes(ids: readonly string[]): Promise<void>;
  /** Delete the old store itself. */
  dropLegacyOutcomes(): Promise<void>;
}

export const DB_NAME = 'sprinter';
const LEGACY = 'outcomes';

type Db = IDBPDatabase<SprinterSchema>;

export async function openStore(name: string = DB_NAME): Promise<Store> {
  let connection: Promise<Db> | null = null;

  const connect = (version?: number): Promise<Db> =>
    openDB<SprinterSchema>(name, version, {
      upgrade(database) {
        if (!database.objectStoreNames.contains('kv')) {
          database.createObjectStore('kv');
        }
        if (version !== undefined && database.objectStoreNames.contains(LEGACY)) {
          database.deleteObjectStore(LEGACY);
        }
      },
      blocking() {
        // Another tab wants a newer version: step aside; the next request reopens.
        const open = connection;
        connection = null;
        void open?.then((db) => db.close());
      },
      terminated() {
        connection = null;
      },
    });

  const db = (): Promise<Db> => (connection ??= connect());
  await db(); // fail now (private mode, no IndexedDB), not on the first request

  return {
    get: async (key) => (await db()).get('kv', key),
    async set(key, value) {
      const tx = (await db()).transaction('kv', 'readwrite');
      await Promise.all([tx.store.put(value, key), tx.done]);
    },
    async remove(key) {
      const tx = (await db()).transaction('kv', 'readwrite');
      await Promise.all([tx.store.delete(key), tx.done]);
    },
    async legacyOutcomes() {
      const current = await db();
      return current.objectStoreNames.contains(LEGACY) ? current.getAll(LEGACY) : null;
    },
    async deleteLegacyOutcomes(ids) {
      const current = await db();
      if (!current.objectStoreNames.contains(LEGACY)) {
        return;
      }
      const tx = current.transaction(LEGACY, 'readwrite');
      await Promise.all([...ids.map((id) => tx.store.delete(id)), tx.done]);
    },
    async dropLegacyOutcomes() {
      const current = await db();
      if (!current.objectStoreNames.contains(LEGACY)) {
        return;
      }
      const next = current.version + 1;
      connection = null;
      current.close(); // waits for running transactions; new requests wait for `next`
      connection = connect(next);
      await connection;
    },
  };
}
