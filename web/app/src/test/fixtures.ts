/** Test fixtures without any UI: a fixed clock and a fresh IndexedDB per test. */
import type { Epoch } from '@sprinter/engine';
import { amsterdamToEpoch } from '../domain/time.ts';
import { openStore, type Store } from '../storage/db.ts';

/** Friday 11 December 2026, 14:00 in Amsterdam (13:00 UTC). */
export const T0: Epoch = amsterdamToEpoch(2026, 12, 11, 14, 0);

let dbCounter = 0;

export async function freshStore(): Promise<Store> {
  dbCounter += 1;
  return openStore(`sprinter-test-${dbCounter}-${Math.random().toString(36).slice(2)}`);
}
