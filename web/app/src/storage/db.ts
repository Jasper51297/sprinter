/**
 * What Sprinter keeps on the phone, in IndexedDB (database `sprinter`), store `kv`:
 *
 * - `lastSearch`: the latest search's answers (its pages: the first answer and those "Earlier"
 *   and "Later" added, each with the time it arrived) and the id of the account it belongs to,
 *   so results and live mode survive a restart. Signing out and deleting the account remove
 *   it.
 * - `deviceToken`, `profiles`, `activeProfile`: written by the single-user app version (the
 *   device token, the edited mobility profiles and the one searches used). The app only reads
 *   them for the claim of the first admin account, which sends the edited profiles to the
 *   server; a successful claim deletes all three, and the device token is also deleted once
 *   the server has an admin account. Profiles otherwise live on the server, with the account.
 *
 * - `legacyOwner`: the id of the account that outcomes logged on this phone by an earlier app
 *   version go to (written by this phone's claim, or when an account's owner chooses to add
 *   them). Without it, no account gets them unasked.
 * - `language`: the language chosen in Settings ('nl' or 'en'; absent or 'auto': the
 *   device's). It belongs to the phone, not to an account.
 * - `recentStations`: the stations of the latest searches (at most 8 ids) with the id of the
 *   account they belong to, shown to that account only. Signing out removes them, like
 *   `lastSearch`.
 * - `installHint`: true once the iPhone "Add to Home Screen" hint was dismissed.
 *
 * The session itself is a cookie the app cannot read; nothing here is a credential except a
 * leftover device token.
 *
 * Outcomes live on the server. In a database created by an earlier app version, an `outcomes`
 * store holds outcomes logged on the phone. `legacyOutcomes` reads it, and
 * `deleteLegacyOutcomes` deletes records by key once the server holds them
 * (`domain/legacy-outcomes.ts`). The store itself stays, empty: the app opens the database at
 * whatever version it has and never upgrades it, so a tab still running an earlier version, which
 * keeps the database open and may still write to that store, never blocks this one.
 *
 * Every write resolves only after its transaction has committed (`tx.done`), so "saved" on
 * screen means saved on the phone.
 */
import { openDB, type DBSchema, type IDBPDatabase } from 'idb';

interface SprinterSchema extends DBSchema {
  kv: { key: string; value: unknown };
  /** Only in databases created by an earlier app version (key path `record.id`). */
  outcomes: { key: IDBValidKey; value: unknown };
}

export type KvKey =
  | 'profiles'
  | 'activeProfile'
  | 'deviceToken'
  | 'lastSearch'
  | 'legacyOwner'
  | 'language'
  | 'recentStations'
  | 'installHint';

/** One record of the old `outcomes` store, with its key. */
export interface LegacyEntry {
  readonly key: IDBValidKey;
  readonly value: unknown;
}

export interface Store {
  get(key: KvKey): Promise<unknown>;
  set(key: KvKey, value: unknown): Promise<void>;
  remove(key: KvKey): Promise<void>;
  /** The records in the old `outcomes` store; null when the database has no such store. */
  legacyOutcomes(): Promise<LegacyEntry[] | null>;
  /** Delete these records (by key) from the old store. */
  deleteLegacyOutcomes(keys: readonly IDBValidKey[]): Promise<void>;
}

export const DB_NAME = 'sprinter';
const LEGACY = 'outcomes';

type Db = IDBPDatabase<SprinterSchema>;

export async function openStore(name: string = DB_NAME): Promise<Store> {
  let connection: Promise<Db> | null = null;

  // No version: an existing database opens as it is; a new one is created with `kv` only.
  const connect = (): Promise<Db> =>
    openDB<SprinterSchema>(name, undefined, {
      upgrade(database) {
        if (!database.objectStoreNames.contains('kv')) {
          database.createObjectStore('kv');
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
      if (!current.objectStoreNames.contains(LEGACY)) {
        return null;
      }
      const tx = current.transaction(LEGACY, 'readonly');
      const [keys, values] = await Promise.all([tx.store.getAllKeys(), tx.store.getAll(), tx.done]);
      return keys.map((key, i) => ({ key, value: values[i] }));
    },
    async deleteLegacyOutcomes(keys) {
      const current = await db();
      if (!current.objectStoreNames.contains(LEGACY) || keys.length === 0) {
        return;
      }
      const tx = current.transaction(LEGACY, 'readwrite');
      await Promise.all([...keys.map((key) => tx.store.delete(key)), tx.done]);
    },
  };
}
