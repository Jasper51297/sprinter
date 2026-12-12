import { describe, expect, it } from 'vitest';
import { freshDbName, freshStore } from '../test/fixtures.ts';
import { createLegacyDb, storeNames } from '../test/legacy-db.ts';
import { openStore } from './db.ts';

const old = (id: string, at: number) => ({ record: { id, at }, display: null });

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
    await store.dropLegacyOutcomes(); // nothing to drop
    expect(await storeNames(name)).toEqual(['kv']);
  });

  it('reads, trims and then deletes the outcomes store of an earlier version', async () => {
    const name = freshDbName();
    await createLegacyDb(name, [old('a', 10), old('b', 20)], { deviceToken: 'kept' });
    const store = await openStore(name);
    expect(await store.legacyOutcomes()).toEqual([old('a', 10), old('b', 20)]);
    await store.deleteLegacyOutcomes(['a']);
    expect(await store.legacyOutcomes()).toEqual([old('b', 20)]);

    // A request started before the store is dropped still finishes; later ones use the new
    // connection.
    const pending = store.get('deviceToken');
    await store.dropLegacyOutcomes();
    expect(await pending).toBe('kept');
    expect(await store.legacyOutcomes()).toBeNull();
    expect(await store.get('deviceToken')).toBe('kept');
    await store.set('profiles', { x: 1 });
    expect(await storeNames(name)).toEqual(['kv']);

    // A fresh start opens the upgraded database as it is.
    const again = await openStore(name);
    expect(await again.get('profiles')).toEqual({ x: 1 });
    expect(await again.legacyOutcomes()).toBeNull();
  });

  it('steps aside when another tab upgrades the database', async () => {
    const name = freshDbName();
    await createLegacyDb(name, [old('a', 10)]);
    const first = await openStore(name);
    const second = await openStore(name);
    await second.dropLegacyOutcomes(); // would wait forever if `first` kept its connection
    expect(await first.legacyOutcomes()).toBeNull();
    expect(await first.get('deviceToken')).toBeUndefined();
  });

  it('works for a store opened by the test helper', async () => {
    const store = await freshStore();
    await store.set('activeProfile', 'sprint');
    expect(await store.get('activeProfile')).toBe('sprint');
  });
});
