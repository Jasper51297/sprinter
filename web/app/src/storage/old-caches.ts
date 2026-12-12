/**
 * Cache Storage an earlier app version filled with timetable snapshot files, station maps and the
 * delay model (several MB). The app deletes it at every start; once it is gone, that is a no-op.
 */
export const OLD_DATA_CACHE = 'sprinter-data-v1';

/** True when the old cache existed and was deleted. Never throws. */
export async function removeOldCaches(
  storage: Pick<CacheStorage, 'delete'> | undefined = globalThis.caches,
): Promise<boolean> {
  if (storage === undefined) {
    return false;
  }
  try {
    return await storage.delete(OLD_DATA_CACHE);
  } catch {
    return false;
  }
}
