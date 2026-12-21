// Earlier and later options on the results screen (decision M20): each press is one search for
// the hour after the last or before the first departure shown, whose new options join both lists
// in departure order; a button is disabled while its page loads; an hour without anything new
// says so; options added keep their own answer (coach advice uses its snapshot); refreshing asks
// every page that still holds an option ahead again; the pages survive a restart; a search
// holds at most six pages.
import type { SearchRequest, SearchView } from '@sprinter/contracts';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { MAX_PAGES } from '../domain/pages.ts';
import { formatClock } from '../domain/time.ts';
import { ApiFailure } from '../engine/http.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { shiftAnswer } from '../test/fixtures.ts';
import {
  ACCOUNT_ID,
  freshStore,
  renderApp,
  SAMPLE,
  SAMPLE_NOW,
  saveSearch,
} from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

const HOUR = 3600;
const WINDOW = SAMPLE.result.window ?? { start: 0, end: 0 };

/** A stand-in whose every answer (each a page: the first search is saved) comes from `page`. */
const answers = (page: (request: SearchRequest) => SearchView) => fixtureEngine({ view: page });

async function openResults(engine = fixtureEngine()) {
  const store = await freshStore();
  await saveSearch(store, SAMPLE, SAMPLE_NOW);
  const rendered = await renderApp({ engine, store, hash: '#/results' });
  await screen.findByRole('region', { name: 'Sprinter bets' });
  return rendered;
}

const cards = (): string[] =>
  within(screen.getByRole('region', { name: 'Sprinter bets' }))
    .getAllByRole('heading', { level: 4 })
    .map((h) => h.textContent?.slice(0, 5) ?? '');

describe('earlier and later options', () => {
  it('Later searches the hour after the departures shown and adds its options in order', async () => {
    const user = userEvent.setup();
    const next = { ...shiftAnswer(SAMPLE, HOUR), snapshotId: SAMPLE.snapshotId };
    let release: () => void = () => undefined;
    const engine = fixtureEngine({
      view: () => next,
    });
    const slow = { ...engine };
    slow.search = async (request) => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return engine.search(request);
    };
    await openResults(slow);
    const bets = SAMPLE.result.aggressive.length;
    expect(cards()).toHaveLength(bets);

    await user.click(screen.getByRole('button', { name: 'Later options' }));
    // While the page loads, both buttons wait.
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Earlier options' })).toBeDisabled();
    release();
    const added = next.result.aggressive.length + next.result.baseline.length;
    expect(await screen.findByText(`${added} more options.`)).toBeInTheDocument();
    expect(engine.searches).toEqual([
      {
        from: SAMPLE.query.from,
        to: SAMPLE.query.to,
        departAfter: WINDOW.end,
        earlierS: 0,
        windowS: HOUR,
        maxTransfers: SAMPLE.query.maxTransfers,
        profileId: SAMPLE.query.profile.id,
        modes: null,
      },
    ]);
    const shown = [...SAMPLE.result.aggressive, ...next.result.aggressive].map((it) =>
      formatClock(it.departure),
    );
    expect(cards()).toEqual(shown);
    expect(await screen.findByRole('button', { name: 'Later options' })).toBeEnabled();
  });

  it('says when an hour holds nothing more, and goes on from there', async () => {
    const user = userEvent.setup();
    // The server answers the same itineraries again: nothing new.
    const engine = answers((request) => ({
      ...SAMPLE,
      query: { ...SAMPLE.query, departAfter: request.departAfter ?? 0, earlierS: 0 },
      result: {
        ...SAMPLE.result,
        window: { start: request.departAfter ?? 0, end: (request.departAfter ?? 0) + HOUR },
      },
    }));
    await openResults(engine);
    await user.click(screen.getByRole('button', { name: 'Later options' }));
    expect(
      await screen.findByText(
        `Nothing more leaves between ${formatClock(WINDOW.end)} and ${formatClock(WINDOW.end + HOUR)}.`,
      ),
    ).toBeInTheDocument();
    expect(cards()).toHaveLength(SAMPLE.result.aggressive.length);
    await user.click(screen.getByRole('button', { name: 'Later options' }));
    await waitFor(() => expect(engine.searches).toHaveLength(2));
    expect(engine.searches[1]?.departAfter).toBe(WINDOW.end + HOUR);
  });

  it('Earlier asks for the hour before, and stops once the clock cut it', async () => {
    const user = userEvent.setup();
    // The server started the hour at its clock: 20 minutes before the first departure.
    const cut = WINDOW.start - 20 * 60;
    const engine = answers(() => ({
      ...SAMPLE,
      query: { ...SAMPLE.query, departAfter: WINDOW.start, earlierS: HOUR, windowS: 0 },
      result: {
        ...SAMPLE.result,
        window: { start: cut, end: WINDOW.start },
        baseline: [],
        aggressive: [],
      },
    }));
    await openResults(engine);
    await user.click(screen.getByRole('button', { name: 'Earlier options' }));
    await waitFor(() => expect(engine.searches).toHaveLength(1));
    expect(engine.searches[0]).toMatchObject({
      departAfter: WINDOW.start,
      earlierS: HOUR,
      windowS: 0,
    });
    expect(await screen.findByText('Earlier departures have left.')).toBeInTheDocument();
    // The status line can show before the button is back from "Searching…".
    expect(await screen.findByRole('button', { name: 'Earlier options' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Later options' })).toBeEnabled();
  });

  it('says why a page could not be added, and keeps the lists', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await openResults(engine);
    engine.failure = new ApiFailure(
      'rate-limited',
      'Too many requests: try again in 12 s.',
      429,
      'rate-limited',
      12,
    );
    await user.click(screen.getByRole('button', { name: 'Later options' }));
    expect(await screen.findByText(/Too many requests: try again in 12 s/)).toBeInTheDocument();
    expect(cards()).toHaveLength(SAMPLE.result.aggressive.length);
  });

  it('an option a page added keeps its own answer: coach advice asks with its snapshot', async () => {
    const user = userEvent.setup();
    const next = { ...shiftAnswer(SAMPLE, HOUR), snapshotId: 'later-snapshot' };
    const engine = fixtureEngine({ view: () => next });
    await openResults(engine);
    await user.click(screen.getByRole('button', { name: 'Later options' }));
    await screen.findByText(/more options\./);
    const last = SAMPLE.result.aggressive.length + next.result.aggressive.length - 1;
    await user.click(
      within(screen.getAllByRole('article')[last] ?? document.body).getByRole('link'),
    );
    await waitFor(() => expect(engine.coaches).toHaveLength(1));
    expect(engine.coaches[0]).toMatchObject({
      snapshotId: 'later-snapshot',
      askedAt: next.result.askedAt,
    });
  });

  it('keeps the pages across a restart, and refresh asks every page again', async () => {
    const user = userEvent.setup();
    const next = shiftAnswer(SAMPLE, HOUR);
    const engine = fixtureEngine({ view: () => next });
    const { store, unmount } = await openResults(engine);
    await user.click(screen.getByRole('button', { name: 'Later options' }));
    await screen.findByText(/more options\./);
    const saved = (await store.get('lastSearch')) as { pages: unknown[] };
    expect(saved.pages).toHaveLength(2);
    unmount();

    // A restart: the same lists from the phone, and Refresh asks both pages' questions.
    const again = fixtureEngine();
    await renderApp({ store, engine: again, hash: '#/results' });
    await screen.findByRole('region', { name: 'Sprinter bets' });
    expect(cards()).toHaveLength(2 * SAMPLE.result.aggressive.length);
    await screen.findByRole('region', { name: 'Sprinter bets' });
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(again.searches).toHaveLength(2));
    expect(again.searches.map((r) => r.departAfter)).toEqual([
      SAMPLE.query.departAfter,
      next.query.departAfter,
    ]);
  });

  it('holds at most six pages: after five presses both buttons stay disabled and say why', async () => {
    const user = userEvent.setup();
    // Each press finds the hour it asked for, on other trips.
    const engine = answers((request) =>
      shiftAnswer(SAMPLE, (request.departAfter ?? 0) - (SAMPLE.query.departAfter ?? 0)),
    );
    await openResults(engine);
    for (let press = 1; press < MAX_PAGES; press++) {
      expect(screen.queryByTestId('more-full')).toBeNull();
      // The button is back from "Searching…" once the previous page is in.
      const later = await screen.findByRole('button', { name: 'Later options' });
      await waitFor(() => expect(later).toBeEnabled());
      await user.click(later);
      await waitFor(() => expect(engine.searches).toHaveLength(press));
      await screen.findByText(/more options?\./);
    }
    expect(await screen.findByTestId('more-full')).toHaveTextContent(
      'That is as much as one search shows: 5 more hours. Plan a new search for other times.',
    );
    expect(await screen.findByRole('button', { name: 'Later options' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Earlier options' })).toBeDisabled();
    expect(engine.searches).toHaveLength(MAX_PAGES - 1);
  });

  it('a saved search keeps its first six pages, and says so in Dutch too', async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    const pages = Array.from({ length: MAX_PAGES + 2 }, (_, i) => ({
      view: i === 0 ? SAMPLE : shiftAnswer(SAMPLE, i * HOUR),
      receivedAt: SAMPLE_NOW,
    }));
    await store.set('lastSearch', { pages, accountId: ACCOUNT_ID });
    await renderApp({ engine: fixtureEngine(), store, hash: '#/results' });
    const full = await screen.findByTestId('more-full');
    expect(full).toHaveTextContent(
      'Meer laat één zoekopdracht niet zien: 5 uur extra. Plan een nieuwe reis voor andere tijden.',
    );
    // The bets of six pages (each bet is an article).
    expect(screen.getAllByRole('article')).toHaveLength(
      MAX_PAGES * SAMPLE.result.aggressive.length,
    );
  });

  it('refresh asks again only the pages that still hold an option ahead', async () => {
    const user = userEvent.setup();
    const next = shiftAnswer(SAMPLE, HOUR);
    const all = [...SAMPLE.result.aggressive, ...SAMPLE.result.baseline];
    // Every option of the first page has left; the second page's still leave.
    const clock = Math.max(...all.map((it) => it.departure)) + 60;
    const store = await freshStore();
    await store.set('lastSearch', {
      pages: [
        { view: SAMPLE, receivedAt: clock - 120 },
        { view: next, receivedAt: clock - 30 },
      ],
      accountId: ACCOUNT_ID,
    });
    const engine = fixtureEngine({ view: () => next });
    await renderApp({ engine, store, now: () => clock, hash: '#/results' });
    await screen.findByRole('region', { name: 'Sprinter bets' });
    // The lists are as fresh as the pages still to be asked again.
    expect(screen.getByTestId('updated')).toHaveTextContent('Updated 30 s ago.');
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(engine.searches).toHaveLength(1));
    expect(engine.searches[0]?.departAfter).toBe(next.query.departAfter);
  });
});
