/**
 * Everything Sprinter keeps on the phone, in IndexedDB (CLAUDE.md rule 9: journey history,
 * outcome logs and calibration never leave the device unless you export them yourself).
 *
 * - `outcomes`: your logged transfer outcomes (OutcomeRecord + display names).
 * - `kv`: settings: edited profiles, active profile, device token, last search.
 *
 * Every write resolves only after its transaction has committed (`tx.done`), so "saved" on
 * screen means saved on the phone: a reload or a closed tab right after cannot lose it.
 */
import type { OutcomeRecord } from '@sprinter/contracts';
import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import type { StoredOutcome } from '../domain/outcome.ts';

interface SprinterSchema extends DBSchema {
  outcomes: { key: string; value: StoredOutcome; indexes: { 'by-at': number } };
  kv: { key: string; value: unknown };
}

export type KvKey = 'profiles' | 'activeProfile' | 'deviceToken' | 'lastSearch';

export interface Store {
  addOutcome(outcome: StoredOutcome): Promise<void>;
  setSpare(id: string, spareS: number | null): Promise<void>;
  deleteOutcome(id: string): Promise<void>;
  /** Newest first. */
  listOutcomes(): Promise<StoredOutcome[]>;
  /** Adds records whose id is new; existing ids are kept as they are. */
  importOutcomes(records: readonly OutcomeRecord[]): Promise<{ added: number; skipped: number }>;
  get(key: KvKey): Promise<unknown>;
  set(key: KvKey, value: unknown): Promise<void>;
  remove(key: KvKey): Promise<void>;
}

export const DB_NAME = 'sprinter';

export async function openStore(name: string = DB_NAME): Promise<Store> {
  const db: IDBPDatabase<SprinterSchema> = await openDB<SprinterSchema>(name, 1, {
    upgrade(database) {
      const outcomes = database.createObjectStore('outcomes', { keyPath: 'record.id' });
      outcomes.createIndex('by-at', 'record.at');
      database.createObjectStore('kv');
    },
  });
  return {
    async addOutcome(outcome) {
      const tx = db.transaction('outcomes', 'readwrite');
      await Promise.all([tx.store.put(outcome), tx.done]);
    },
    async setSpare(id, spareS) {
      const tx = db.transaction('outcomes', 'readwrite');
      const existing = await tx.store.get(id);
      if (existing !== undefined) {
        await tx.store.put({ ...existing, record: { ...existing.record, spare_s: spareS } });
      }
      await tx.done;
    },
    async deleteOutcome(id) {
      const tx = db.transaction('outcomes', 'readwrite');
      await Promise.all([tx.store.delete(id), tx.done]);
    },
    async listOutcomes() {
      const all = await db.getAllFromIndex('outcomes', 'by-at');
      return all.reverse();
    },
    async importOutcomes(records) {
      const tx = db.transaction('outcomes', 'readwrite');
      let added = 0;
      for (const record of records) {
        if ((await tx.store.getKey(record.id)) === undefined) {
          await tx.store.add({ record, display: null });
          added += 1;
        }
      }
      await tx.done;
      return { added, skipped: records.length - added };
    },
    get: (key) => db.get('kv', key),
    async set(key, value) {
      const tx = db.transaction('kv', 'readwrite');
      await Promise.all([tx.store.put(value, key), tx.done]);
    },
    async remove(key) {
      const tx = db.transaction('kv', 'readwrite');
      await Promise.all([tx.store.delete(key), tx.done]);
    },
  };
}
