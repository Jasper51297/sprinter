import type { LiveResponse, RideLeg, SearchView, TransferLeg } from '@sprinter/contracts';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiFailure } from '../engine/http.ts';
import { setLanguageChoice, t } from '../i18n/index.ts';
import { BEST_BET, freshStore, renderApp, SAMPLE, saveSearch } from '../test/helpers.tsx';
import { fixtureEngine, memoryAccounts, memoryOutcomes } from '../test/server.ts';

/**
 * The sample's best bet: Sprinter 5019 arrives at Rotterdam Centraal 09:03 on platform 6,
 * Intercity 28531 leaves 09:05 from 14; Sprinter needs 59 s (Running, whistle not counted).
 */
const BEST = SAMPLE.result.aggressive[BEST_BET]!;
const ARR = (BEST.legs[0] as RideLeg).arrival;
const DEP = (BEST.legs[2] as RideLeg).departure;
const LEG = BEST.legs[1] as TransferLeg;

async function setUp() {
  const store = await freshStore();
  await saveSearch(store);
  return store;
}

function liveResponse(
  fetchedAt: number,
  opts: { inDelay?: number; platform?: string } = {},
): LiveResponse {
  const stop = {
    station_code: 'rtd',
    planned_arrival: null,
    actual_arrival: null,
    planned_departure: null,
    actual_departure: null,
    planned_platform: null,
    actual_platform: null,
    cancelled: false,
  };
  return {
    trains: [
      {
        train_number: '5019',
        service_date: '20261214',
        fetched_at: fetchedAt,
        source: 'ns',
        stops: [{ ...stop, planned_arrival: ARR, actual_arrival: ARR + (opts.inDelay ?? 0) }],
      },
      {
        train_number: '28531',
        service_date: '20261214',
        fetched_at: fetchedAt,
        source: 'ns',
        stops: [
          {
            ...stop,
            planned_departure: DEP,
            actual_departure: DEP,
            planned_platform: '14',
            actual_platform: opts.platform ?? null,
          },
        ],
      },
    ],
  };
}

describe('live mode', () => {
  beforeEach(() => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('goes GO → NO-GO with the fallback → STALE, polling every 15 s', async () => {
    const store = await setUp();
    let now = ARR - 120;
    let mode: 'on-time' | 'late' | 'down' = 'on-time';
    const fetchMock = vi.fn<typeof fetch>(() => {
      if (mode === 'down') {
        return Promise.reject(new TypeError('offline'));
      }
      const body = liveResponse(now, { inDelay: mode === 'late' ? 120 : 0 });
      return Promise.resolve(new Response(JSON.stringify(body)));
    });
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });

    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    expect(screen.getByText("61 s to spare by Sprinter's estimate.")).toBeInTheDocument();
    expect(screen.getByTestId('platform')).toHaveTextContent('14');
    expect(screen.getByTestId('countdown')).toHaveTextContent('3:40');
    const init = fetchMock.mock.calls[0]![1]!;
    expect(new Headers(init.headers).get('Authorization')).toBeNull();
    expect(JSON.parse(init.body as string)).toEqual({
      service_date: '20261214',
      train_numbers: ['5019', '28531'],
    });

    mode = 'late';
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(screen.getByTestId('fallback')).toHaveTextContent(
      '2531 at 09:20, arriving 09:57 (+15 min)',
    );

    mode = 'down';
    now += 61;
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('STALE'));
    expect(screen.getByTestId('age')).toHaveTextContent('No connection to your Sprinter server.');
  });

  it('is never GO when the session has ended: the sign-in screen follows', async () => {
    const store = await setUp();
    const accounts = memoryAccounts();
    const fetchMock = vi.fn(() => {
      accounts.endSession(); // ended on the server (expired, revoked, account disabled)
      return Promise.resolve(
        new Response(JSON.stringify({ detail: 'signed out' }), { status: 401 }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, accounts, now: () => ARR - 120, hash: `#/bet/${BEST_BET}/live/1` });
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('You were signed out. Sign in again.');
    expect(screen.queryByTestId('verdict')).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    // Signed out, by whatever path: the latest search leaves the phone.
    await waitFor(async () => expect(await store.get('lastSearch')).toBeUndefined());
  });

  it("asks the server to re-estimate after a platform change, with the search's snapshot", async () => {
    const store = await setUp();
    const now = ARR - 120;
    const engine = fixtureEngine({
      reestimate: async () => ({ ...LEG.needed, seconds: 150 }),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify(liveResponse(now, { platform: '12' })))),
      ),
    );
    await renderApp({ store, engine, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(screen.getByTestId('platform')).toHaveTextContent('12');
    expect(screen.getByText(/Platform \(CHANGED\)/)).toBeInTheDocument();
    expect(engine.reestimates).toEqual([
      {
        complexIdx: LEG.complexIdx,
        fromPlatformIdx: LEG.from.plannedIdx,
        toPlatformCode: '12',
        inboundTripIdx: LEG.inboundTripIdx,
        onwardTripIdx: LEG.onwardTripIdx,
        at: ARR,
        profileId: SAMPLE.query.profile.id,
        snapshotId: SAMPLE.snapshotId,
      },
    ]);
  });

  it('offers a new search when the server has a newer timetable (409)', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const store = await setUp();
    const now = ARR - 120;
    const engine = fixtureEngine({
      reestimate: () =>
        Promise.reject(
          new ApiFailure(
            'snapshot-changed',
            'The timetable on your server was updated after this search. Search again.',
            409,
            'snapshot-changed',
          ),
        ),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify(liveResponse(now, { platform: '12' })))),
      ),
    );
    await renderApp({ store, engine, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    expect(await screen.findByTestId('reestimate-problem')).toHaveTextContent(
      'New platform, but no new estimate: The timetable on your server was updated after this search. Search again.',
    );
    // No estimate for the new platform: never GO.
    expect(screen.getByTestId('verdict')).toHaveTextContent('TIGHT');
    await user.click(screen.getByRole('button', { name: 'Search again' }));
    await waitFor(() => expect(window.location.hash).toBe('#/results'));
    expect(engine.searches).toHaveLength(1);
    expect(engine.searches[0]).toMatchObject({
      from: SAMPLE.query.from,
      to: SAMPLE.query.to,
      departAfter: SAMPLE.query.departAfter,
    });
  });

  it('says why "Search again" failed, in the language active when it is drawn', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const store = await setUp();
    const now = ARR - 120;
    const engine = fixtureEngine({
      reestimate: () =>
        Promise.reject(
          new ApiFailure(
            'snapshot-changed',
            () => t('error.snapshotChanged'),
            409,
            'snapshot-changed',
          ),
        ),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify(liveResponse(now, { platform: '12' })))),
      ),
    );
    await renderApp({ store, engine, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    await screen.findByTestId('reestimate-problem');
    engine.failure = new ApiFailure('unavailable', () => t('error.busy'), 503, 'busy');
    await user.click(screen.getByRole('button', { name: 'Search again' }));
    expect(
      await screen.findByText(
        'Search again failed: Your Sprinter server is busy. Try again in a moment.',
      ),
    ).toBeInTheDocument();
    act(() => setLanguageChoice('nl'));
    expect(
      screen.getByText(
        'Opnieuw zoeken mislukt: Je Sprinter-server heeft het druk. Probeer het zo opnieuw.',
      ),
    ).toBeInTheDocument();
  });

  /** Live data with the onward train moved to platform 12; an engine whose re-estimates follow `answers`. */
  async function platformChange(answers: (() => Promise<number>)[]) {
    const store = await setUp();
    const now = ARR - 120;
    let calls = 0;
    const engine = fixtureEngine({
      reestimate: async () => {
        const answer = answers[Math.min(calls, answers.length - 1)]!;
        calls += 1;
        return { ...LEG.needed, seconds: await answer() };
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify(liveResponse(now, { platform: '12' })))),
      ),
    );
    const outcomes = memoryOutcomes();
    await renderApp({ store, engine, outcomes, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    return { engine, outcomes };
  }
  const fail = (failure: ApiFailure) => () => Promise.reject(failure);
  const ok = (seconds: number) => () => Promise.resolve(seconds);
  const noConnection = new ApiFailure('no-connection', 'No connection to your Sprinter server.');

  it('tries a failed re-estimate again, says so, and then uses the answer', async () => {
    const { engine } = await platformChange([fail(noConnection), ok(150)]);
    expect(await screen.findByTestId('reestimate-problem')).toHaveTextContent(
      'New platform, no new estimate yet: No connection to your Sprinter server. Trying again in 5 s.',
    );
    expect(screen.getByTestId('verdict')).toHaveTextContent('TIGHT'); // never GO meanwhile
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(screen.queryByTestId('reestimate-problem')).toBeNull();
    expect(engine.reestimates).toHaveLength(2);
  });

  it('waits for the Retry-After of a 429', async () => {
    const limited = new ApiFailure(
      'rate-limited',
      'Too many searches: try again in 12 s.',
      429,
      'rate-limited',
      12,
    );
    const { engine } = await platformChange([fail(limited), ok(150)]);
    expect(await screen.findByTestId('reestimate-problem')).toHaveTextContent(
      'Trying again in 12 s.',
    );
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    expect(engine.reestimates).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    await waitFor(() => expect(engine.reestimates).toHaveLength(2));
  });

  it('tries again at once when the phone comes back online', async () => {
    const offline = new ApiFailure(
      'offline',
      'Offline: Sprinter needs a connection to your server.',
    );
    const { engine } = await platformChange([fail(offline), ok(150)]);
    expect(await screen.findByTestId('reestimate-problem')).toHaveTextContent(
      'Trying again when the phone is back online.',
    );
    act(() => {
      window.dispatchEvent(new Event('online'));
    });
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(engine.reestimates).toHaveLength(2);
  });

  it('does not try again after a refusal', async () => {
    const refused = new ApiFailure('refused', 'Your Sprinter server refused this request.', 403);
    const { engine } = await platformChange([fail(refused), ok(150)]);
    expect(await screen.findByTestId('reestimate-problem')).toHaveTextContent(
      'New platform, but no new estimate: Your Sprinter server refused this request.',
    );
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(engine.reestimates).toHaveLength(1);
    expect(screen.getByTestId('reestimate-problem')).not.toHaveTextContent('Trying again');
  });

  it('an outcome logged in live mode records the live platform and the re-estimate', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const { outcomes } = await platformChange([ok(150)]);
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    await user.click(screen.getByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Missed it' }));
    await screen.findByText('Logged: Missed it.');
    const [stored] = [...outcomes.items.values()];
    const b = LEG.needed.breakdown; // the re-estimate's breakdown in this test
    expect(stored?.record.live).toEqual({
      platform_code: '12',
      platform_changed: true,
      available_s: DEP - ARR,
      needed_s: 150,
      movement_s: b.onPlatform + b.horizontal + b.vertical,
      age_s: 0,
    });
    // The transfer and the prediction stay those of the search.
    expect(stored?.record.transfer.to_platform_id).toBe('2993758');
  });

  it('an outcome logged on STALE live data records how old the data was', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const store = await setUp();
    const now = ARR - 120;
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response(JSON.stringify(liveResponse(now - 90))))),
    );
    const outcomes = memoryOutcomes();
    await renderApp({ store, outcomes, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    // STALE shows before the live data arrives too: wait for the data itself.
    await waitFor(() => expect(screen.getByTestId('age')).toHaveTextContent('Live data 90 s old.'));
    expect(screen.getByTestId('verdict')).toHaveTextContent('STALE');
    await user.click(screen.getByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Just made it' }));
    await screen.findByText('Logged: Just made it.');
    const [stored] = [...outcomes.items.values()];
    expect(stored?.record.live).toEqual({
      platform_code: '14',
      platform_changed: false,
      available_s: DEP - ARR,
      needed_s: null,
      movement_s: null,
      age_s: 90,
    });
  });
});

describe('a change to a tram', () => {
  /** The sample with its best bet's onward ride a tram from stop A (no train number). */
  const TRAM: SearchView = {
    ...SAMPLE,
    lookup: {
      ...SAMPLE.lookup,
      platforms: {
        ...SAMPLE.lookup.platforms,
        [LEG.to.plannedIdx]: {
          ...SAMPLE.lookup.platforms[LEG.to.plannedIdx]!,
          code: 'A',
          mode: 'tram',
        },
      },
      trips: {
        ...SAMPLE.lookup.trips,
        [LEG.onwardTripIdx]: {
          ...SAMPLE.lookup.trips[LEG.onwardTripIdx]!,
          mode: 'tram',
          product: null,
          trainNumber: null,
        },
      },
    },
  };

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('names the tram stop, asks for the train only and is never GO', async () => {
    const store = await freshStore();
    await saveSearch(store, TRAM);
    const now = ARR - 120;
    const fetchMock = vi.fn<typeof fetch>(() => {
      const body = liveResponse(now);
      return Promise.resolve(new Response(JSON.stringify({ trains: body.trains.slice(0, 1) })));
    });
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });

    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^TIGHT$/));
    expect(screen.getByTestId('platform')).toHaveTextContent(/^stop A$/);
    expect(
      screen.getByText('One side has no live data (tram, metro or bus): planned times used.'),
    ).toBeInTheDocument();
    expect(JSON.parse(fetchMock.mock.calls[0]![1]!.body as string)).toEqual({
      service_date: '20261214',
      train_numbers: ['5019'],
    });
  });

  it('shows the tram stop in the transfer detail, in Dutch too', async () => {
    const store = await freshStore();
    await saveSearch(store, TRAM);
    await renderApp({ store, hash: `#/bet/${BEST_BET}/transfer/1` });
    expect(await screen.findByText('platform 6 → stop A')).toBeInTheDocument();
    setLanguageChoice('nl');
    expect(await screen.findByText('spoor 6 → perron A')).toBeInTheDocument();
  });
});
