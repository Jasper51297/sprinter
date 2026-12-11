import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import type { AppEngine, RealtimeStatus, SearchOptions, SearchView } from '../engine/api.ts';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { freshStore, renderApp, T0 } from '../test/helpers.tsx';

interface Spy extends AppEngine {
  readonly calls: { readonly view: SearchView; readonly options: SearchOptions | undefined }[];
}

/** The demo network shown as real data; each search gets the next realtime status. */
function engineWith(statuses: RealtimeStatus[]): Spy {
  const fake = createFakeEngine(T0);
  const calls: Spy['calls'] = [];
  return {
    ...fake,
    calls,
    status: async () => ({ ...(await fake.status()), demo: false }),
    search: async (query, options) => {
      const realtime = statuses.length > 1 ? statuses.shift()! : statuses[0]!;
      const view = { ...(await fake.search(query, options)), realtime };
      calls.push({ view, options });
      return view;
    },
  };
}

async function search(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(screen.getByRole('button', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('asd');
  await user.click(screen.getByRole('button', { name: /Amsterdam Centraal/ }));
  await user.click(screen.getByRole('button', { name: 'Search' }));
  await screen.findByRole('heading', { name: 'Sprinter bets' });
}

const LIVE: RealtimeStatus = { kind: 'live', asOf: T0 - 40, ageS: 40, notRefreshed: null };

describe('realtime status on screen', () => {
  it('shows the live data age in the header and says delays were applied', async () => {
    const user = userEvent.setup();
    const engine = engineWith([LIVE]);
    await renderApp({ engine });
    expect(await screen.findByTestId('live-status')).toHaveTextContent('Live: not checked yet');
    await search(user);
    // The search passes the clock so the worker can judge how old the overlay is.
    expect(engine.calls[0]?.options).toEqual({ now: T0 });
    expect(screen.getByTestId('live-status')).toHaveTextContent('Live: 40 s old');
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(
      /^Live delays applied: .*\(live data 40 s old\)\.$/,
    );
  });

  it('says "Planned times only (offline)" in the header and on the results', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: engineWith([{ kind: 'planned', reason: 'offline' }]) });
    await search(user);
    expect(screen.getByTestId('live-status')).toHaveTextContent('Planned times only (offline)');
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(
      'Planned times only (offline): delays, cancellations and platform changes are not included.',
    );
    expect(screen.getByTestId('realtime-note')).toHaveClass('planned');
  });

  it('Refresh asks the same question again with fresh live data', async () => {
    const user = userEvent.setup();
    const engine = engineWith([{ kind: 'planned', reason: 'unavailable' }, LIVE]);
    const { store } = await renderApp({ engine });
    await search(user);
    expect(screen.getByTestId('live-status')).toHaveTextContent(
      'Planned times only (live data unavailable)',
    );
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(screen.getByTestId('live-status')).toHaveTextContent('Live: 40 s old'),
    );
    expect(engine.calls).toHaveLength(2);
    expect(engine.calls[1]?.view.query).toEqual(engine.calls[0]?.view.query);
    expect(engine.calls[1]?.options).toEqual({ now: T0 });
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(/^Live delays applied/);
    // The saved search carries its status (never the overlay itself).
    const saved = (await store.get('lastSearch')) as SearchView;
    expect(saved.realtime).toEqual(LIVE);
  });

  it('results saved before realtime existed say planned times only', async () => {
    const store = await freshStore();
    const fake = createFakeEngine(T0);
    const view = await fake.search({
      from: 'stoparea:sdm',
      to: 'stoparea:asd',
      departAfter: T0,
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 3,
    });
    // As saved by an older version: no `realtime` field.
    const old = { query: view.query, result: view.result, lookup: view.lookup };
    await store.set('lastSearch', old);
    await renderApp({ store, engine: engineWith([LIVE]), hash: '#/results' });
    expect(await screen.findByTestId('realtime-note')).toHaveTextContent(
      /^Planned times only: delays, cancellations and platform changes are not included\.$/,
    );
    // Nothing was asked yet in this session.
    expect(screen.getByTestId('live-status')).toHaveTextContent('Live: not checked yet');
  });

  it('a saved status it does not recognise also counts as planned times only', async () => {
    const store = await freshStore();
    const view = await createFakeEngine(T0).search({
      from: 'stoparea:sdm',
      to: 'stoparea:asd',
      departAfter: T0,
      windowS: 3600,
      profile: DEFAULT_PROFILES.running,
      maxTransfers: 3,
    });
    await store.set('lastSearch', { ...view, realtime: { kind: 'planned', reason: 'lunar' } });
    await renderApp({ store, engine: engineWith([LIVE]), hash: '#/results' });
    expect(await screen.findByTestId('realtime-note')).toHaveTextContent(
      /^Planned times only: delays/,
    );
  });
});
