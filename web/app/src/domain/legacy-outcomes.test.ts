/**
 * Outcomes an earlier version kept on the phone go to the server once, by import, and leave the
 * phone only after the server confirmed.
 */
import type { OutcomeExport, StoredOutcome, TransferLeg } from '@sprinter/contracts';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApiFailure } from '../engine/http.ts';
import { openStore } from '../storage/db.ts';
import { freshDbName, SAMPLE, SAMPLE_NOW } from '../test/fixtures.ts';
import { renderApp } from '../test/helpers.tsx';
import { createLegacyDb, storeNames } from '../test/legacy-db.ts';
import { memoryOutcomes } from '../test/server.ts';
import { discardLegacyOutcomes, keptExport, uploadLegacyOutcomes } from './legacy-outcomes.ts';
import { buildOutcomeRecord } from './outcome.ts';
import { rankAggressive } from './ranking.ts';

const LEG = rankAggressive(SAMPLE.result.aggressive, null).ranked[0]!.legs[1] as TransferLeg;

function logged(id: string, at: number): StoredOutcome {
  return buildOutcomeRecord({
    id,
    at,
    leg: LEG,
    lookup: SAMPLE.lookup,
    profileId: 'running',
    outcome: 'room',
  })!;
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

const deps = (store: Awaited<ReturnType<typeof openStore>>, log = memoryOutcomes()) => ({
  store,
  outcomes: log,
  now: SAMPLE_NOW,
  appVersion: '0.1.0',
});

describe('uploading outcomes an earlier version kept on the phone', () => {
  it('uploads them in one import, then deletes the old store', async () => {
    const { name, store } = await legacyStore([logged('a', 10), logged('b', 20)]);
    const log = memoryOutcomes();
    const result = await uploadLegacyOutcomes(deps(store, log));
    expect(result).toEqual({ kind: 'done', added: 2, skipped: 0, kept: [] });
    expect(log.imports).toHaveLength(1);
    const file = JSON.parse(log.imports[0]!) as OutcomeExport;
    expect(file).toEqual({
      format_version: 1,
      exported_at: SAMPLE_NOW,
      app_version: '0.1.0',
      records: [logged('a', 10).record, logged('b', 20).record],
    });
    expect(await store.legacyOutcomes()).toBeNull();
    expect(await storeNames(name)).toEqual(['kv']);
    expect(await store.get('deviceToken')).toBe('device-token-for-tests');

    // Once: a second run finds nothing to upload.
    expect(await uploadLegacyOutcomes(deps(store, log))).toEqual({
      kind: 'done',
      added: 0,
      skipped: 0,
      kept: [],
    });
    expect(log.imports).toHaveLength(1);
  });

  it('keeps everything on the phone when the server does not confirm', async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    const log = memoryOutcomes();
    log.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    expect(await uploadLegacyOutcomes(deps(store, log))).toEqual({
      kind: 'failed',
      message: 'No connection to your Sprinter server.',
    });
    expect(await store.legacyOutcomes()).toEqual([logged('a', 10)]);

    // The next attempt (the server is back) uploads them.
    log.failure = null;
    expect(await uploadLegacyOutcomes(deps(store, log))).toMatchObject({ kind: 'done', added: 1 });
    expect(await store.legacyOutcomes()).toBeNull();
  });

  it("an upload the server already holds adds nothing (the server's import skips known ids)", async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    const log = memoryOutcomes([logged('a', 10)]);
    expect(await uploadLegacyOutcomes(deps(store, log))).toEqual({
      kind: 'done',
      added: 0,
      skipped: 1,
      kept: [],
    });
    expect(await store.legacyOutcomes()).toBeNull();
  });

  it('keeps records the server would refuse, until you delete them', async () => {
    const { name, store } = await legacyStore([logged('a', 10), DEMO]);
    const log = memoryOutcomes();
    const result = await uploadLegacyOutcomes(deps(store, log));
    expect(result).toEqual({ kind: 'done', added: 1, skipped: 0, kept: [DEMO.record] });
    expect(await store.legacyOutcomes()).toEqual([DEMO]);
    expect(keptExport([DEMO.record], SAMPLE_NOW, '0.1.0')).toEqual({
      format_version: 1,
      exported_at: SAMPLE_NOW,
      app_version: '0.1.0',
      records: [DEMO.record],
    });
    await discardLegacyOutcomes(store);
    expect(await storeNames(name)).toEqual(['kv']);
  });

  it('deletes an empty old store without asking the server', async () => {
    const { name, store } = await legacyStore([]);
    const log = memoryOutcomes();
    expect(await uploadLegacyOutcomes(deps(store, log))).toMatchObject({ kind: 'done', added: 0 });
    expect(log.imports).toEqual([]);
    expect(await storeNames(name)).toEqual(['kv']);
  });
});

describe('the app uploads old outcomes once it reaches the server', () => {
  it('moves them, says so in History, and lists them from the server', async () => {
    const user = userEvent.setup();
    const { name, store } = await legacyStore([logged('a', 10), DEMO]);
    const outcomes = memoryOutcomes();
    await renderApp({ store, outcomes, hash: '#/history' });
    expect(
      await screen.findByText(
        'Moved 1 outcome(s) logged on this phone by an earlier version of Sprinter to your server.',
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText('Room to spare')).toBeInTheDocument();
    expect(outcomes.items.has('a')).toBe(true);

    const kept = screen.getByText(/1 outcome\(s\) logged on this phone .* cannot be uploaded/);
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
    expect(await storeNames(name)).toEqual(['kv']);
  });

  it('says when the upload has to wait, and keeps the records', async () => {
    const { store } = await legacyStore([logged('a', 10)]);
    const outcomes = memoryOutcomes();
    outcomes.failure = new ApiFailure('server', 'Your Sprinter server had a problem (HTTP 500).');
    await renderApp({ store, outcomes, hash: '#/history' });
    expect(
      await screen.findByText(/are not uploaded yet: Your Sprinter server had a problem/),
    ).toBeInTheDocument();
    expect(await store.legacyOutcomes()).toEqual([logged('a', 10)]);
  });
});
