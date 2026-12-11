import type { LiveResponse } from '@sprinter/contracts';
import type { RideLeg } from '@sprinter/engine';
import { act, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { rankAggressive } from '../domain/ranking.ts';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { freshStore, renderApp, T0 } from '../test/helpers.tsx';

async function setUp(token: string | null) {
  const store = await freshStore();
  const engine = createFakeEngine(T0);
  const view = await engine.search({
    from: 'stoparea:sdm',
    to: 'stoparea:asd',
    departAfter: T0,
    windowS: 3600,
    profile: DEFAULT_PROFILES.brisk,
    maxTransfers: 3,
  });
  await store.set('lastSearch', view);
  if (token !== null) {
    await store.set('deviceToken', token);
  }
  const best = rankAggressive(view.result.aggressive, null).ranked[0]!;
  const inbound = best.legs[0] as RideLeg;
  const onward = best.legs[2] as RideLeg;
  return { store, engine, arr: inbound.arrival, dep: onward.departure };
}

function liveResponse(
  fetchedAt: number,
  arr: number,
  dep: number,
  opts: { inDelay?: number; platform?: string } = {},
): LiveResponse {
  const stop = {
    station_code: 'ut',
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
        train_number: '2811',
        service_date: '20261211',
        fetched_at: fetchedAt,
        source: 'ns',
        stops: [{ ...stop, planned_arrival: arr, actual_arrival: arr + (opts.inDelay ?? 0) }],
      },
      {
        train_number: '3511',
        service_date: '20261211',
        fetched_at: fetchedAt,
        source: 'ns',
        stops: [
          {
            ...stop,
            planned_departure: dep,
            actual_departure: dep,
            planned_platform: '19',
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
    const { store, engine, arr, dep } = await setUp('device-token-for-tests');
    let now = arr - 120;
    let mode: 'on-time' | 'late' | 'down' = 'on-time';
    const fetchMock = vi.fn<typeof fetch>(() => {
      if (mode === 'down') {
        return Promise.reject(new TypeError('offline'));
      }
      const body = liveResponse(now, arr, dep, { inDelay: mode === 'late' ? 120 : 0 });
      return Promise.resolve(new Response(JSON.stringify(body)));
    });
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, engine, now: () => now, hash: '#/bet/0/live/1' });

    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    // The whistle is not counted by default (M11): 65 s + 20 s.
    expect(screen.getByText("85 s to spare by Sprinter's estimate.")).toBeInTheDocument();
    expect(screen.getByTestId('platform')).toHaveTextContent('19');
    expect(screen.getByTestId('countdown')).toHaveTextContent('3:40');
    const init = fetchMock.mock.calls[0]![1]!;
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer device-token-for-tests');
    expect(JSON.parse(init.body as string)).toEqual({
      service_date: '20261211',
      train_numbers: ['2811', '3511'],
    });

    mode = 'late';
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(screen.getByTestId('fallback')).toHaveTextContent(
      '3513 at 14:35, arriving 15:04 (+9 min)',
    );

    mode = 'down';
    now += 61;
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('STALE'));
    expect(screen.getByTestId('age')).toHaveTextContent('Cannot reach the server.');
  });

  it('is never GO without a device token', async () => {
    const { store, engine, arr } = await setUp(null);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await renderApp({ store, engine, now: () => arr - 120, hash: '#/bet/0/live/1' });
    expect(await screen.findByTestId('verdict')).toHaveTextContent('STALE');
    expect(screen.getByTestId('age')).toHaveTextContent('No device token');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('re-estimates after a platform change and says NO-GO when the new walk is too long', async () => {
    const { store, engine, arr, dep } = await setUp('device-token-for-tests');
    const now = arr - 120;
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response(JSON.stringify(liveResponse(now, arr, dep, { platform: '12' }))),
        ),
      ),
    );
    await renderApp({ store, engine, now: () => now, hash: '#/bet/0/live/1' });
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent('NO-GO'));
    expect(screen.getByTestId('platform')).toHaveTextContent('12');
    expect(screen.getByText(/Platform \(CHANGED\)/)).toBeInTheDocument();
  });
});
