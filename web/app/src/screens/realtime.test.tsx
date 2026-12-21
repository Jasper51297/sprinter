import type { SearchView } from '@sprinter/contracts';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { RealtimeStatus } from '../engine/api.ts';
import {
  freshStore,
  renderApp,
  SAMPLE,
  SAMPLE_NOW,
  saveSearch,
  searchSample,
} from '../test/helpers.tsx';
import { DEFAULT_EARLIER_S, fixtureEngine, sampleFor } from '../test/server.ts';

const LIVE: RealtimeStatus = { kind: 'live', asOf: SAMPLE_NOW - 40, ageS: 40, notRefreshed: null };

/** Each search answers with the next realtime status (the last one repeats). */
function engineWith(statuses: RealtimeStatus[]) {
  return fixtureEngine({
    view: (request, n) => ({
      ...sampleFor(request),
      realtime: statuses[Math.min(n, statuses.length - 1)]!,
    }),
  });
}

describe('realtime status on screen (decided by the server)', () => {
  it('shows the live data age in the header and says delays were applied', async () => {
    const user = userEvent.setup();
    let now = SAMPLE_NOW;
    await renderApp({ engine: engineWith([LIVE]), now: () => now });
    await searchSample(user);
    expect(screen.getByTestId('live-status')).toHaveTextContent('Live: 40 s old');
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(
      /^Live delays applied: .* known to your server when you searched \(live data 40 s old\)\.$/,
    );
    expect(screen.getByTestId('realtime-note')).not.toHaveClass('planned');
    // The header age grows from the moment the answer arrived (not from the phone's clock
    // compared with the server's).
    now += 100;
    await user.click(screen.getByRole('link', { name: 'Search' }));
    expect(await screen.findByTestId('live-status')).toHaveTextContent('Live: 2 min old');
  });

  it('says when the server had to use an older overlay', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: engineWith([{ ...LIVE, notRefreshed: 'unavailable' }]) });
    await searchSample(user);
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(
      /\(live data 40 s old\)\. The server could not refresh it \(live data unavailable\)\.$/,
    );
    expect(screen.getByTestId('live-status')).toHaveTextContent(
      'Live: 40 s old, not refreshed (live data unavailable)',
    );
  });

  it('says "Planned times only" with the reason in the header and on the results', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: engineWith([{ kind: 'planned', reason: 'stale' }]) });
    await searchSample(user);
    expect(screen.getByTestId('live-status')).toHaveTextContent(
      'Planned times only (live data too old)',
    );
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(
      'Planned times only (live data too old): delays, cancellations and platform changes are not included.',
    );
    expect(screen.getByTestId('realtime-note')).toHaveClass('planned');
  });

  it('Refresh asks the same question again and shows the new status', async () => {
    const user = userEvent.setup();
    const engine = engineWith([{ kind: 'planned', reason: 'unavailable' }, LIVE]);
    const { store } = await renderApp({ engine });
    await searchSample(user);
    expect(screen.getByTestId('live-status')).toHaveTextContent(
      'Planned times only (live data unavailable)',
    );
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(screen.getByTestId('live-status')).toHaveTextContent('Live: 40 s old'),
    );
    expect(engine.searches).toHaveLength(2);
    // The same question, naming the earlier departures the first answer searched.
    expect(engine.searches[1]).toEqual({ ...engine.searches[0], earlierS: DEFAULT_EARLIER_S });
    expect(screen.getByTestId('realtime-note')).toHaveTextContent(/^Live delays applied/);
    // The saved search carries its status (never the overlay itself).
    const saved = (await store.get('lastSearch')) as {
      pages: { view: SearchView; receivedAt: number }[];
    };
    expect(saved.pages).toHaveLength(1);
    expect(saved.pages[0]?.view.realtime).toEqual(LIVE);
    expect(saved.pages[0]?.receivedAt).toBe(SAMPLE_NOW);
  });

  it('a saved search survives a restart; one in an older format is dropped', async () => {
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, hash: '#/results' });
    expect(await screen.findByTestId('realtime-note')).toHaveTextContent(
      /^Planned times only \(live data unavailable\)/,
    );

    const old = await freshStore();
    // As an earlier version saved it: the view itself, without a snapshot id.
    const withoutSnapshot: Partial<SearchView> = { ...SAMPLE };
    delete withoutSnapshot.snapshotId;
    await old.set('lastSearch', withoutSnapshot);
    await renderApp({ store: old, hash: '#/results' });
    expect(await screen.findAllByText('No search yet.')).not.toHaveLength(0);
  });

  it('before any search, the header shows what the server would use now', async () => {
    await renderApp({
      engine: fixtureEngine({
        status: {
          ...(await fixtureEngine().status()),
          realtime: { ...LIVE, ageS: 25 },
        },
      }),
    });
    expect(await screen.findByTestId('live-status')).toHaveTextContent('Live: 25 s old');
  });
});
