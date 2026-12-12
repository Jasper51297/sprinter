/** An IndexedDB database as an earlier app version left it: `outcomes` next to `kv`. */
import { openDB } from 'idb';

export async function createLegacyDb(
  name: string,
  outcomes: readonly unknown[],
  kv: Readonly<Record<string, unknown>> = {},
): Promise<void> {
  const db = await openDB(name, 1, {
    upgrade(database) {
      const store = database.createObjectStore('outcomes', { keyPath: 'record.id' });
      store.createIndex('by-at', 'record.at');
      database.createObjectStore('kv');
    },
  });
  const tx = db.transaction(['outcomes', 'kv'], 'readwrite');
  for (const o of outcomes) {
    void tx.objectStore('outcomes').put(o);
  }
  for (const [key, value] of Object.entries(kv)) {
    void tx.objectStore('kv').put(value, key);
  }
  await tx.done;
  db.close();
}

export async function storeNames(name: string): Promise<string[]> {
  const db = await openDB(name);
  const names = [...db.objectStoreNames];
  db.close();
  return names.sort();
}
