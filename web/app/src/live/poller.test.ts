import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { startLivePolling, type LivePollState } from './poller.ts';

const request = { service_date: '20261211', train_numbers: ['2811', '3511'] as [string, string] };
const good = { trains: [] };

function respond(status: number, body: unknown = good, headers: Record<string, string> = {}) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers }));
}

describe('startLivePolling', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('POSTs the request body with the bearer token, same-origin, every 15 s', async () => {
    const fetchFn = vi.fn<typeof fetch>(() => respond(200));
    const updates: LivePollState[] = [];
    const stop = startLivePolling({
      request,
      token: 'secret-token',
      onUpdate: (s) => updates.push(s),
      fetchFn,
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchFn).toHaveBeenCalledTimes(1);
    const [url, init] = fetchFn.mock.calls[0]!;
    expect(url).toBe('/api/live');
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe(JSON.stringify(request));
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer secret-token');
    expect(init?.credentials).toBe('same-origin');
    expect(updates.at(-1)?.response).toEqual(good);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(fetchFn).toHaveBeenCalledTimes(2);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchFn).toHaveBeenCalledTimes(2);
  });

  it('does not call the server without a token', () => {
    const fetchFn = vi.fn(() => respond(200));
    const updates: LivePollState[] = [];
    startLivePolling({ request, token: null, onUpdate: (s) => updates.push(s), fetchFn });
    expect(fetchFn).not.toHaveBeenCalled();
    expect(updates.at(-1)?.error).toBe('no-token');
  });

  it('stops on 401 and backs off on 429', async () => {
    const unauthorized = vi.fn(() => respond(401));
    const u: LivePollState[] = [];
    startLivePolling({ request, token: 't', onUpdate: (s) => u.push(s), fetchFn: unauthorized });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(unauthorized).toHaveBeenCalledTimes(1);
    expect(u.at(-1)?.error).toBe('unauthorized');

    const limited = vi.fn(() => respond(429, {}, { 'Retry-After': '120' }));
    const stop = startLivePolling({
      request,
      token: 't',
      onUpdate: () => undefined,
      fetchFn: limited,
    });
    await vi.advanceTimersByTimeAsync(100_000);
    expect(limited).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(limited).toHaveBeenCalledTimes(2);
    stop();
  });

  it('keeps the last good data when the network fails or the reply is malformed', async () => {
    let call = 0;
    const fetchFn = vi.fn(() => {
      call += 1;
      if (call === 1) {
        return respond(200);
      }
      return call === 2 ? Promise.reject(new TypeError('offline')) : respond(200, { trains: 7 });
    });
    const updates: LivePollState[] = [];
    const stop = startLivePolling({
      request,
      token: 't',
      onUpdate: (s) => updates.push(s),
      fetchFn,
    });
    await vi.advanceTimersByTimeAsync(31_000);
    expect(updates.map((s) => s.error)).toEqual([null, 'offline', 'bad-response']);
    expect(updates.at(-1)?.response).toEqual(good);
    stop();
  });
});
