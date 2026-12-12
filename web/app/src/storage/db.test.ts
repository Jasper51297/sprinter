import { openDB } from 'idb';
import { describe, expect, it } from 'vitest';
import { freshDbName, freshStore } from '../test/fixtures.ts';
import { createLegacyDb, storeNames } from '../test/legacy-db.ts';
import { openStore } from './db.ts';

const old = (id: string, at: number) => ({ record: { id, at }, display: null });

/** Resolves with the value, or rejects when `promise` is still pending after `ms`. */
function within<T>(promise: Promise<T>, ms = 1000): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((_, reject) =>
      setTimeout(() => reject(new Error(`pending after ${ms} ms`)), ms),
    ),
  ]);
}

async function version(name: string): Promise<number> {
  const db = await openDB(name);
  const v = db.version;
  db.close();
  return v;
}

describe('local store (IndexedDB)', () => {
  it('stores settings, and only settings, in a new database', async () => {
    const name = freshDbName();
    const store = await openStore(name);
    expect(await store.get('deviceToken')).toBeUndefined();
    await store.set('deviceToken', 'abc');
    expect(await store.get('deviceToken')).toBe('abc');
    await store.remove('deviceToken');
    expect(await store.get('deviceToken')).toBeUndefined();
    expect(await store.legacyOutcomes()).toBeNull();
    await store.deleteLegacyOutcomes(['a']); // nothing to delete
    expect(await storeNames(name)).toEqual(['kv']);
  });

  it('reads and deletes records of an earlier version by key, never changing the database version', async () => {
    const name = freshDbName();
    await createLegacyDb(name, [old('a', 10), old('b', 20)], { deviceToken: 'kept' });
    const store = await openStore(name);
    expect(await store.legacyOutcomes()).toEqual([
      { key: 'a', value: old('a', 10) },
      { key: 'b', value: old('b', 20) },
    ]);
    await store.deleteLegacyOutcomes(['a', 'b']);
    expect(await store.legacyOutcomes()).toEqual([]);
    expect(await store.get('deviceToken')).toBe('kept');
    // The old store stays, empty; the database keeps its version.
    expect(await storeNames(name)).toEqual(['kv', 'outcomes']);
    expect(await version(name)).toBe(1);
  });

  it('works while a tab of an earlier version keeps the database open and writes to it', async () => {
    const name = freshDbName();
    await createLegacyDb(name, [old('a', 10)], { deviceToken: 'tok' });
    // The earlier version opened the database at version 1, with no versionchange handler.
    const oldTab = await openDB(name, 1);
    const store = await openStore(name);
    expect(await within(store.get('deviceToken'))).toBe('tok');
    await within(store.deleteLegacyOutcomes(['a']));
    await oldTab.put('outcomes', old('b', 30));
    expect(await within(store.legacyOutcomes())).toEqual([{ key: 'b', value: old('b', 30) }]);
    await within(store.set('profiles', { x: 1 }));
    expect(await within(store.get('profiles'))).toEqual({ x: 1 });
    oldTab.close();
  });

  it('works for a store opened by the test helper', async () => {
    const store = await freshStore();
    await store.set('activeProfile', 'sprint');
    expect(await store.get('activeProfile')).toBe('sprint');
  });
});
