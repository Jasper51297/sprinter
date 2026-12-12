// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { OLD_DATA_CACHE, removeOldCaches } from './old-caches.ts';

describe('removeOldCaches', () => {
  it("deletes the earlier version's data cache, and only that", async () => {
    const names = new Set([OLD_DATA_CACHE, 'workbox-precache-v2-http://localhost/']);
    const storage = { delete: async (name: string) => names.delete(name) };
    expect(await removeOldCaches(storage)).toBe(true);
    expect([...names]).toEqual(['workbox-precache-v2-http://localhost/']);
    expect(await removeOldCaches(storage)).toBe(false); // gone: nothing to do
  });

  it('never fails the start: no Cache Storage, or one that throws', async () => {
    expect(await removeOldCaches(undefined)).toBe(false);
    const broken = {
      delete: async (): Promise<boolean> => {
        throw new Error('SecurityError');
      },
    };
    expect(await removeOldCaches(broken)).toBe(false);
  });
});
