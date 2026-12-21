// Results that keep themselves current: a countdown to each departure, the same question asked
// again every 60 s while the screen is visible and an option still departs ahead, a pause while
// the page is hidden, the server's Retry-After after a rate limit, a stop after the last
// departure, and the selected option kept on screen after a refresh.
import { act, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SearchView } from '@sprinter/contracts';
import { departsText } from '../components/Options.tsx';
import { optionKey } from '../domain/identity.ts';
import { formatClock } from '../domain/time.ts';
import { ApiFailure } from '../engine/http.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { freshStore, renderApp, SAMPLE, SAMPLE_NOW, saveSearch } from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

describe('the countdown', () => {
  it('counts down in whole minutes, then "now", then "departed"', () => {
    const dep = 10_000;
    expect(departsText(dep, dep - 7 * 60 - 59)).toBe('departs in 7 min');
    expect(departsText(dep, dep - 65 * 60)).toBe('departs in 1 h 05 min');
    expect(departsText(dep, dep - 59)).toBe('departs now');
    expect(departsText(dep, dep)).toBe('departs now');
    expect(departsText(dep, dep + 1)).toBe('departed');
    setLanguageChoice('nl');
    expect(departsText(dep, dep - 65 * 60)).toBe('vertrekt over 1 u 05 min');
    expect(departsText(dep, dep + 1)).toBe('vertrokken');
  });
});

describe('results that refresh themselves', () => {
  let visibility: DocumentVisibilityState = 'visible';

  beforeEach(() => {
    vi.useFakeTimers({
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'],
    });
    vi.setSystemTime(SAMPLE_NOW * 1000);
    visibility = 'visible';
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  const clock = () => Math.floor(Date.now() / 1000);
  /** Lets storage, requests and renders finish (Testing Library's polling waits on timers). */
  const settle = async () => {
    for (let i = 0; i < 10; i++) {
      await act(async () => {
        await new Promise((resolve) => setImmediate(resolve));
        await vi.advanceTimersByTimeAsync(0);
      });
    }
  };
  const advance = async (seconds: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(seconds * 1000);
    });
    await settle();
  };
  const setVisible = (shown: boolean) => {
    visibility = shown ? 'visible' : 'hidden';
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
  };

  async function openResults(engine = fixtureEngine(), hash = '#/results') {
    const store = await freshStore();
    await saveSearch(store, SAMPLE, SAMPLE_NOW);
    await renderApp({ engine, store, now: clock, hash });
    await settle();
    return engine;
  }

  it('shows each option counting down, and asks again every 60 s', async () => {
    const engine = await openResults();
    expect(screen.getByText('Sprinter bets')).toBeInTheDocument();
    const first = SAMPLE.result.aggressive[0];
    expect(first).toBeDefined();
    if (first === undefined) {
      return;
    }
    // 08:14 from 07:55: the bets are in departure order (decision M17).
    expect(departsText(first.departure, SAMPLE_NOW)).toBe('departs in 19 min');
    expect(screen.getAllByRole('article')[0]).toHaveTextContent('departs in 19 min');
    expect(screen.getByTestId('updated')).toHaveTextContent(
      'Updated 0 s ago. It updates by itself every minute while this screen is open.',
    );
    await advance(30);
    expect(screen.getByTestId('updated')).toHaveTextContent('Updated 30 s ago.');
    expect(engine.searches).toHaveLength(0);
    await advance(30);
    expect(engine.searches).toHaveLength(1);
    // The same question: same stations, time, window and profile.
    expect(engine.searches[0]).toMatchObject({
      from: SAMPLE.query.from,
      to: SAMPLE.query.to,
      departAfter: SAMPLE.query.departAfter,
      profileId: SAMPLE.query.profile.id,
    });
    await advance(59);
    expect(engine.searches).toHaveLength(1);
    await advance(1);
    expect(engine.searches).toHaveLength(2);
  });

  it('pauses while the page is hidden and asks at once when it is shown again', async () => {
    const engine = await openResults();
    expect(screen.getByText('Sprinter bets')).toBeInTheDocument();
    setVisible(false);
    await advance(180);
    expect(engine.searches).toHaveLength(0);
    setVisible(true);
    await advance(0);
    expect(engine.searches).toHaveLength(1);
  });

  it("waits the server's Retry-After after another failure, and says so", async () => {
    const engine = await openResults();
    expect(screen.getByText('Sprinter bets')).toBeInTheDocument();
    engine.failure = new ApiFailure('unavailable', 'The server is busy.', 503, 'busy', 120);
    await advance(60);
    expect(engine.searches).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Not updated: The server is busy. It tries again by itself.',
    );
    engine.failure = null;
    await advance(119);
    expect(engine.searches).toHaveLength(1);
    await advance(1);
    expect(engine.searches).toHaveLength(2);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('waits at least a minute after a busy server, whatever its Retry-After', async () => {
    const engine = await openResults();
    expect(screen.getByText('Sprinter bets')).toBeInTheDocument();
    engine.failure = new ApiFailure('unavailable', 'The server is busy.', 503, 'busy', 2);
    await advance(60);
    expect(engine.searches).toHaveLength(1);
    // Busy again and again: one attempt a minute, never one every 2 s.
    await advance(59);
    expect(engine.searches).toHaveLength(1);
    await advance(1);
    expect(engine.searches).toHaveLength(2);
    await advance(30);
    expect(engine.searches).toHaveLength(2);
    // Refresh still asks at once.
    engine.failure = null;
    act(() => screen.getByRole('button', { name: 'Refresh' }).click());
    await settle();
    expect(engine.searches).toHaveLength(3);
    expect(screen.queryByRole('alert')).toBeNull();
    await advance(59);
    expect(engine.searches).toHaveLength(3);
    await advance(1);
    expect(engine.searches).toHaveLength(4);
  });

  it('stops after a rate limit until Refresh works again', async () => {
    const engine = await openResults();
    expect(screen.getByText('Sprinter bets')).toBeInTheDocument();
    engine.failure = new ApiFailure(
      'rate-limited',
      'Too many requests: try again in 2 min.',
      429,
      'rate-limited',
      120,
    );
    await advance(60);
    expect(engine.searches).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Not updated: Too many requests: try again in 2 min.',
    );
    expect(screen.getByRole('alert')).not.toHaveTextContent('It tries again by itself.');
    expect(screen.getByTestId('updated')).toHaveTextContent(
      'It does not update by itself after too many requests: press Refresh to update it.',
    );
    // Nothing is asked by itself, however long it waits.
    engine.failure = null;
    await advance(600);
    expect(engine.searches).toHaveLength(1);
    // Refresh asks at once; once it worked, it refreshes by itself again.
    act(() => screen.getByRole('button', { name: 'Refresh' }).click());
    await settle();
    expect(engine.searches).toHaveLength(2);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByTestId('updated')).toHaveTextContent(
      'It updates by itself every minute while this screen is open.',
    );
    await advance(60);
    expect(engine.searches).toHaveLength(3);
  });

  it('a Refresh refused for its rate stops it too, and a new search starts it again', async () => {
    const engine = await openResults();
    engine.failure = new ApiFailure('rate-limited', 'Too many requests.', 429, 'rate-limited', 5);
    act(() => screen.getByRole('button', { name: 'Refresh' }).click());
    await settle();
    expect(engine.searches).toHaveLength(1);
    engine.failure = null;
    await advance(300);
    expect(engine.searches).toHaveLength(1);
    // A new search (from the search screen) clears the stop.
    act(() => {
      window.location.hash = '#/search';
    });
    await settle();
    act(() => screen.getByRole('button', { name: 'Search' }).click());
    await settle();
    expect(engine.searches).toHaveLength(2);
    await settle();
    expect(window.location.hash).toBe('#/results');
    await advance(60);
    expect(engine.searches).toHaveLength(3);
  });

  it('stops once every option shown has left', async () => {
    const all = [...SAMPLE.result.aggressive, ...SAMPLE.result.baseline];
    const last = Math.max(...all.map((it) => it.departure));
    vi.setSystemTime((last + 1) * 1000);
    const store = await freshStore();
    await saveSearch(store, SAMPLE, last + 1);
    const engine = fixtureEngine();
    await renderApp({ engine, store, now: clock, hash: '#/results' });
    await settle();
    await advance(300);
    expect(engine.searches).toHaveLength(0);
    expect(screen.getByTestId('updated')).toHaveTextContent(
      'It no longer updates by itself: every option shown has left.',
    );
    expect(screen.getAllByRole('article')[0]).toHaveTextContent('departed');
  });

  it.each(['#/bet/0', '#/bet/0/transfer/1', '#/bet/0/live/1'])(
    'never shows another option when the selected one is gone after a refresh (%s)',
    async (hash) => {
      const [a, b] = SAMPLE.result.aggressive;
      if (a === undefined || b === undefined) {
        throw new Error('the sample has two bets');
      }
      // The refreshed answer no longer has bet 0 (a delay made it impossible, say).
      const dropped: SearchView = {
        ...SAMPLE,
        result: { ...SAMPLE.result, aggressive: SAMPLE.result.aggressive.slice(1) },
      };
      const engine = fixtureEngine({ view: () => dropped });
      // Answers wait at a gate, so the screen can change while one is on its way.
      let gate = Promise.resolve();
      const search = engine.search.bind(engine);
      engine.search = async (request) => {
        await gate;
        return search(request);
      };
      await openResults(engine, '#/bet/0');
      let release: () => void = () => undefined;
      gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      act(() => screen.getByRole('button', { name: 'Refresh' }).click());
      await settle();
      act(() => {
        window.location.hash = hash;
      });
      await settle();
      release();
      await settle();
      const titleB = `${formatClock(b.departure)} → ${formatClock(b.arrival)}`;
      expect(screen.queryByRole('heading', { name: titleB })).toBeNull();
      expect(window.location.hash).toBe('#/results');
      expect(
        screen.getByText(
          'The option you were looking at is no longer in the results after the latest update.',
        ),
      ).toBeVisible();
    },
  );

  it('keeps the selected option on screen when the refresh lists it elsewhere', async () => {
    const [a, b] = SAMPLE.result.aggressive;
    expect(a).toBeDefined();
    expect(b).toBeDefined();
    if (a === undefined || b === undefined) {
      return;
    }
    // The refreshed answer lists the bets the other way round.
    const swapped: SearchView = {
      ...SAMPLE,
      result: { ...SAMPLE.result, aggressive: [...SAMPLE.result.aggressive].reverse() },
    };
    const engine = fixtureEngine({ view: () => swapped });
    await openResults(engine, '#/bet/0');
    const title = `${formatClock(a.departure)} → ${formatClock(a.arrival)}`;
    expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
    await advance(60);
    expect(engine.searches).toHaveLength(1);
    const at = swapped.result.aggressive.findIndex(
      (it) => optionKey(it, swapped.lookup) === optionKey(a, SAMPLE.lookup),
    );
    expect(at).toBe(SAMPLE.result.aggressive.length - 1);
    expect(window.location.hash).toBe(`#/bet/${at}`);
    expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
  });
});
