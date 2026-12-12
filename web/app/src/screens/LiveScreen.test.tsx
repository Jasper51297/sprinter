import type { LiveResponse, RideLeg, TransferLeg } from '@sprinter/contracts';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { rankAggressive } from '../domain/ranking.ts';
import { ApiFailure } from '../engine/http.ts';
import { freshStore, renderApp, SAMPLE, saveSearch, TOKEN } from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

/**
 * The sample's best bet: Sprinter 5019 arrives at Rotterdam Centraal 09:03 on platform 6,
 * Intercity 28531 leaves 09:05 from 14; Sprinter needs 59 s (Running, whistle not counted).
 */
const BEST = rankAggressive(SAMPLE.result.aggressive, null).ranked[0]!;
const ARR = (BEST.legs[0] as RideLeg).arrival;
const DEP = (BEST.legs[2] as RideLeg).departure;
const LEG = BEST.legs[1] as TransferLeg;

async function setUp(token: string | null) {
  const store = await freshStore();
  await saveSearch(store);
  if (token !== null) {
    await store.set('deviceToken', token);
  }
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
    const store = await setUp(TOKEN);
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
    await renderApp({ store, now: () => now, hash: '#/bet/0/live/1' });

    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    expect(screen.getByText("61 s to spare by Sprinter's estimate.")).toBeInTheDocument();
    expect(screen.getByTestId('platform')).toHaveTextContent('14');
    expect(screen.getByTestId('countdown')).toHaveTextContent('3:40');
    const init = fetchMock.mock.calls[0]![1]!;
    expect(new Headers(init.headers).get('Authorization')).toBe(`Bearer ${TOKEN}`);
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

  it('is never GO without a device token', async () => {
    const store = await setUp(null);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, now: () => ARR - 120, hash: '#/bet/0/live/1', token: null });
    expect(await screen.findByTestId('verdict')).toHaveTextContent('STALE');
    expect(screen.getByTestId('age')).toHaveTextContent('No device token');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("asks the server to re-estimate after a platform change, with the search's snapshot", async () => {
    const store = await setUp(TOKEN);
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
    await renderApp({ store, engine, now: () => now, hash: '#/bet/0/live/1' });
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
        profile: SAMPLE.query.profile,
        snapshotId: SAMPLE.snapshotId,
      },
    ]);
  });

  it('offers a new search when the server has a newer timetable (409)', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const store = await setUp(TOKEN);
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
    await renderApp({ store, engine, now: () => now, hash: '#/bet/0/live/1' });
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
});
