import type { OutcomeRecord } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { freshStore } from '../test/fixtures.ts';

const record = (id: string, at: number): OutcomeRecord => ({
  id,
  at,
  transfer: {
    complex_id: 'stoparea:ut',
    from_platform_id: 'ut-18',
    to_platform_id: 'ut-19',
    inbound_trip_id: 'IC 2811@20261211',
    onward_trip_id: 'IC 3511@20261211',
    service_date: '20261211',
  },
  profile_id: 'brisk',
  predicted: { needed_s: 55, available_s: 120, breakdown: {} },
  outcome: 'room',
  spare_s: null,
});

describe('local store (IndexedDB)', () => {
  it('keeps outcomes newest first, edits seconds, deletes', async () => {
    const store = await freshStore();
    await store.addOutcome({ record: record('a', 10), display: null });
    await store.addOutcome({ record: record('b', 20), display: null });
    expect((await store.listOutcomes()).map((o) => o.record.id)).toEqual(['b', 'a']);
    await store.setSpare('a', 12);
    expect((await store.listOutcomes())[1]?.record.spare_s).toBe(12);
    await store.deleteOutcome('b');
    expect(await store.listOutcomes()).toHaveLength(1);
  });

  it('imports only records it does not have yet', async () => {
    const store = await freshStore();
    await store.addOutcome({ record: record('a', 10), display: null });
    expect(await store.importOutcomes([record('a', 10), record('c', 30)])).toEqual({
      added: 1,
      skipped: 1,
    });
  });

  it('stores settings', async () => {
    const store = await freshStore();
    expect(await store.get('deviceToken')).toBeUndefined();
    await store.set('deviceToken', 'abc');
    expect(await store.get('deviceToken')).toBe('abc');
    await store.remove('deviceToken');
    expect(await store.get('deviceToken')).toBeUndefined();
  });
});
