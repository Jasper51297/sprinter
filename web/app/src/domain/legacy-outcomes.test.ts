/**
 * Outcomes an earlier version kept on the phone move to the server one by one, with their display
 * names, and leave the phone only once the server holds them. The database is never upgraded, so
 * a tab still running the earlier version neither blocks the move nor loses what it logs meanwhile.
 */
import type { OutcomeExport, StoredOutcome, TransferLeg } from '@sprinter/contracts';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { openDB } from 'idb';
import { describe, expect, it, vi } from 'vitest';
import { ApiFailure, failureText } from '../engine/http.ts';
import { openStore, type Store } from '../storage/db.ts';
import { BEST_BET, freshDbName, SAMPLE, SAMPLE_NOW } from '../test/fixtures.ts';
import { ACCOUNT_ID, renderApp } from '../test/helpers.tsx';
import { createLegacyDb, storeNames } from '../test/legacy-db.ts';
import { memoryAccounts, memoryOutcomes, type MemoryOutcomes } from '../test/server.ts';
import { discardLegacyOutcomes, keptExport, uploadLegacyOutcomes } from './legacy-outcomes.ts';
import { buildOutcomeRecord } from './outcome.ts';

const LEG = SAMPLE.result.aggressive[BEST_BET]!.legs[1] as TransferLeg;

/** An outcome as an earlier version stored it: no `live` field, display names as shown then. */
function logged(id: string, at: number): StoredOutcome {
  const built = buildOutcomeRecord({
    id,
    at,
    leg: LEG,
    lookup: SAMPLE.lookup,
    profileId: 'running',
    outcome: 'room',
  })!;
  const record = { ...built.record };
  delete record.live;
  return { record, display: built.display };
}

/** As the demo engine of an earlier version logged it: a trip id with a space. */
const DEMO: StoredOutcome = {
  record: {
    ...logged('demo-1', 5).record,
    transfer: { ...logged('demo-1', 5).record.transfer, inbound_trip_id: 'IC 2811@20261211' },
  },
  display: null,
};

async function legacyStore(outcomes: readonly unknown[]) {
  const name = freshDbName();
  await createLegacyDb(name, outcomes, { deviceToken: 'device-token-for-tests' });
  return { name, store: await openStore(name) };
}

const deps = (store: Store, log: MemoryOutcomes = memoryOutcomes()) => ({ store, outcomes: log });

const values = async (store: Store) => (await store.legacyOutcomes())?.map((e) => e.value);

describe('moving outcomes an earlier version kept on the phone', () => {
  it('posts each with its display names, then deletes it from the phone; the store stays', async () => {
    const { name, store } = await legacyStore([logged('a', 10), logged('b', 20)]);
    const log = memoryOutcomes();
    const result = await uploadLegacyOutcomes(deps(store, log));
    expect(result).toEqual({ kind: 'done', moved: 2, kept: [] });
    expect([...log.items.values()]).toEqual([logged('a', 10), logged('b', 20)]);
    expect(log.items.get('a')?.display?.station).toBe('Rotterdam Centraal');
    expect(log.imports).toEqual([]);
    expect(await values(store)).toEqual([]);
    expect(await storeNames(name)).toEqual(['kv', 'outcomes']);
    expect(await store.get('deviceToken')).toBe('device-token-for-tests');

    // A second run finds nothing to move.
    expect(await uploadLegacyOutcomes(deps(store, log))).toEqual({
      kind: 'done',
      moved: 0,
      kept: [],
    });
  });

  it('cleans display names to the server limits; unreadable ones become null', async () => {
    const long = {
      ...logged('long', 10),
      display: { ...logged('x', 0).display!, station: 'S'.repeat(80) },
    };
    const bad = { ...logged('bad', 11), display: { station: 3 } };
    const { store } = await legacyStore([long, bad]);
    const log = memoryOutcomes();
    await uploadLegacyOutcomes(deps(store, log));
    expect(log.items.get('long')?.display?.station).toBe('S'.repeat(60));
    expect(log.items.get('bad')?.display).toBeNull();
  });

  it('a tab of the earlier version keeps the database open and logs during the move: nothing hangs, nothing is lost', async () => {
    const { name, store } = await legacyStore([logged('a', 10)]);
    const oldTab = await openDB(name, 1); // no versionchange handler, as the earlier version had
    const log = memoryOutcomes();
    let release: () => void = () => undefined;
    let started: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const posting = new Promise<void>((resolve) => (started = resolve));
    const add = log.add.bind(log);
    log.add = async (outcome) => {
      started();
      await gate; // the server is answering slowly
      return add(outcome);
    };
    const move = uploadLegacyOutcomes(deps(store, log));
    await posting; // the move has read the old store and is posting its first record
    await oldTab.put('outcomes', logged('b', 20)); // logged in the old tab meanwhile
    expect(await store.get('deviceToken')).toBe('device-token-for-tests'); // storage answers
    release();
    expect(await move).toEqual({ kind: 'done', moved: 1, kept: [] });
    expect([...log.items.keys()]).toEqual(['a']);
    expect(await values(store)).toEqual([logged('b', 20)]); // not deleted unuploaded

    // The next attempt moves it.
    log.add = add;
    expect(await uploadLegacyOutcomes(deps(store, log))).toMatchObject({ moved: 1 });
    expect([...log.items.keys()]).toEqual(['a', 'b']);
    expect(await values(store)).toEqual([]);
    oldTab.close();
  });

  it('stops at a failure; what reached the server is gone from the phone, the rest stays', async () => {
    const { store } = await legacyStore([logged('a', 10), logged('b', 20)]);
    const log = memoryOutcomes();
    const add = log.add.bind(log);
    log.add = async (outcome) => {
      if (outcome.record.id === 'b') {
        throw new ApiFailure('no-connection', 'No connection to your Sprinter server.');
      }
      return add(outcome);
    };
    const result = await uploadLegacyOutcomes(deps(store, log));
    expect(result).toMatchObject({ kind: 'failed', moved: 1 });
    if (result.kind !== 'failed') throw new Error('expected failed');
    expect(failureText(result.error)).toBe('No connection to your Sprinter server.');
    expect(await values(store)).toEqual([logged('b', 20)]);
  });

  it('keeps records the server refuses (422) and those it would refuse, until you delete them', async () => {
    const { name, store } = await legacyStore([logged('a', 10), logged('refused', 15), DEMO]);
    const log = memoryOutcomes();
    const add = log.add.bind(log);
    log.add = async (outcome) => {
      if (outcome.record.id === 'refused') {
        throw new ApiFailure('invalid', 'Your Sprinter server refused the request.', 422);
      }
      return add(outcome);
    };
    const result = await uploadLegacyOutcomes(deps(store, log));
    if (result.kind !== 'done') throw new Error('expected done');
    expect(result.moved).toBe(1);
    expect(result.kept.map((e) => e.key)).toEqual(['demo-1', 'refused']);
    expect(keptExport(result.kept, SAMPLE_NOW, '0.1.0')).toEqual({
      format_version: 1,
      exported_at: SAMPLE_NOW,
      app_version: '0.1.0',
      records: [DEMO.record, logged('refused', 15).record],
    });
    await discardLegacyOutcomes(store, result.kept);
    expect(await values(store)).toEqual([]);
    expect(await storeNames(name)).toEqual(['kv', 'outcomes']);
  });

  it('keeps everything when the server cannot be reached', async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    const log = memoryOutcomes();
    log.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    const result = await uploadLegacyOutcomes(deps(store, log));
    expect(result).toMatchObject({ kind: 'failed', moved: 0 });
    if (result.kind !== 'failed') throw new Error('expected failed');
    expect(failureText(result.error)).toBe('No connection to your Sprinter server.');
    expect(await values(store)).toEqual([logged('a', 10)]);
  });

  it('an export of the kept records is valid JSON for later', () => {
    const file = keptExport([{ key: 'x', value: DEMO }], SAMPLE_NOW, '0.1.0') as OutcomeExport;
    expect(JSON.parse(JSON.stringify(file))).toEqual(file);
  });
});

describe('the app moves old outcomes once it reaches the server', () => {
  it('moves them, says so in History, and lists them with their names', async () => {
    const user = userEvent.setup();
    const { store } = await legacyStore([logged('a', 10), DEMO]);
    await store.set('legacyOwner', ACCOUNT_ID); // this phone's claim created the account
    const outcomes = memoryOutcomes();
    await renderApp({ store, outcomes, hash: '#/history' });
    expect(
      await screen.findByText(
        'Moved 1 outcome logged on this phone by an earlier version of Sprinter to your server.',
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText('Room to spare')).toBeInTheDocument();
    expect(screen.getByText(/Rotterdam Centraal: platform 6 → platform 14/)).toBeInTheDocument();

    const kept = screen.getByText(/1 outcome logged on this phone .* cannot be uploaded/);
    const notice = kept.closest('.legacy-kept') as HTMLElement;
    URL.createObjectURL = vi.fn(() => 'blob:test');
    URL.revokeObjectURL = vi.fn();
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    await user.click(within(notice).getByRole('button', { name: 'Download them' }));
    expect(click).toHaveBeenCalled();
    click.mockRestore();
    await user.click(within(notice).getByRole('button', { name: 'Delete them from this phone' }));
    await waitFor(() => expect(screen.queryByText(/cannot be uploaded/)).toBeNull());
    expect(screen.getByText(/Moved 1 outcome/)).toBeInTheDocument();
    expect(await values(store)).toEqual([]);
  });

  it('says when the move has to wait, and keeps the records', async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    await store.set('legacyOwner', ACCOUNT_ID);
    const outcomes = memoryOutcomes();
    outcomes.failure = new ApiFailure('server', 'Your Sprinter server had a problem (HTTP 500).');
    await renderApp({ store, outcomes, hash: '#/history' });
    expect(
      await screen.findByText(/are not uploaded yet: Your Sprinter server had a problem/),
    ).toBeInTheDocument();
    expect(await values(store)).toEqual([logged('a', 10)]);
  });
});

describe('old outcomes belong to one account only', () => {
  it('another account is asked first, and nothing moves unless it says yes', async () => {
    const user = userEvent.setup();
    const { store } = await legacyStore([logged('a', 10), logged('b', 20)]);
    const outcomes = memoryOutcomes();
    await renderApp({
      store,
      outcomes,
      accounts: memoryAccounts({ username: 'guest' }),
      hash: '#/history',
    });
    const offer = await screen.findByRole('group', { name: 'Outcomes on this phone' });
    expect(offer).toHaveTextContent('This phone holds 2 outcomes logged by an earlier version');
    expect(outcomes.items.size).toBe(0);
    expect(await values(store)).toHaveLength(2);

    await user.click(within(offer).getByRole('button', { name: 'Add them to guest' }));
    expect(
      await screen.findByText(
        'Moved 2 outcomes logged on this phone by an earlier version of Sprinter to your server.',
      ),
    ).toBeInTheDocument();
    expect([...outcomes.items.keys()].sort()).toEqual(['a', 'b']);
    expect(await store.get('legacyOwner')).toBe(ACCOUNT_ID);
  });

  it("an account other than the phone's owner gets no outcomes unasked", async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    await store.set('legacyOwner', 'acct0099someoneelse00000');
    const outcomes = memoryOutcomes();
    await renderApp({ store, outcomes, hash: '#/history' });
    expect(await screen.findByRole('group', { name: 'Outcomes on this phone' })).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(outcomes.items.size).toBe(0);
  });
});
