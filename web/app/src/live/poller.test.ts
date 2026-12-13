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

  it('POSTs the request body as JSON, same-origin (the session cookie), every 15 s', async () => {
    const fetchFn = vi.fn<typeof fetch>(() => respond(200));
    const updates: LivePollState[] = [];
    const stop = startLivePolling({
      request,
      onUpdate: (s) => updates.push(s),
      fetchFn,
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchFn).toHaveBeenCalledTimes(1);
    const [url, init] = fetchFn.mock.calls[0]!;
    expect(url).toBe('/api/live');
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe(JSON.stringify(request));
    expect(new Headers(init?.headers).get('Authorization')).toBeNull();
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
    expect(init?.credentials).toBe('same-origin');
    expect(updates.at(-1)?.response).toEqual(good);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(fetchFn).toHaveBeenCalledTimes(2);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchFn).toHaveBeenCalledTimes(2);
  });

  it('stops on 401 and says the session ended; stops on 403; backs off on 429', async () => {
    const unauthorized = vi.fn(() => respond(401));
    const u: LivePollState[] = [];
    const signedOut = vi.fn();
    startLivePolling({
      request,
      onUpdate: (s) => u.push(s),
      onSignedOut: signedOut,
      fetchFn: unauthorized,
    });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(unauthorized).toHaveBeenCalledTimes(1);
    expect(u.at(-1)?.error).toBe('signed-out');
    expect(signedOut).toHaveBeenCalledTimes(1);

    const forbidden = vi.fn(() => respond(403));
    const f: LivePollState[] = [];
    startLivePolling({ request, onUpdate: (s) => f.push(s), fetchFn: forbidden });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(forbidden).toHaveBeenCalledTimes(1);
    expect(f.at(-1)?.error).toBe('refused');

    const limited = vi.fn(() => respond(429, {}, { 'Retry-After': '120' }));
    const stop = startLivePolling({
      request,
      onUpdate: () => undefined,
      fetchFn: limited,
    });
    await vi.advanceTimersByTimeAsync(100_000);
    expect(limited).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(limited).toHaveBeenCalledTimes(2);
    stop();
  });

  it('names the account, refuses redirects, and stops on 409 account-changed', async () => {
    const fetchFn = vi.fn<typeof fetch>(() =>
      respond(409, { detail: 'another account', code: 'account-changed' }),
    );
    const updates: LivePollState[] = [];
    const changed = vi.fn();
    startLivePolling({
      request,
      account: 'acct0001abcdefghijklmnop',
      onUpdate: (s) => updates.push(s),
      onAccountChanged: changed,
      fetchFn,
    });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchFn).toHaveBeenCalledTimes(1);
    const init = fetchFn.mock.calls[0]![1]!;
    expect(new Headers(init.headers).get('X-Sprinter-Account')).toBe('acct0001abcdefghijklmnop');
    expect(init.redirect).toBe('error');
    expect(updates.at(-1)?.error).toBe('account-changed');
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("keeps the last good data and says so when the account's share of NS calls is spent", async () => {
    let call = 0;
    const fetchFn = vi.fn(() => {
      call += 1;
      return call === 1
        ? respond(200)
        : respond(
            429,
            { detail: 'live data is busy', code: 'rate-limited' },
            { 'Retry-After': '30' },
          );
    });
    const updates: LivePollState[] = [];
    const stop = startLivePolling({ request, onUpdate: (s) => updates.push(s), fetchFn });
    await vi.advanceTimersByTimeAsync(15_000);
    expect(updates.at(-1)).toMatchObject({ error: 'rate-limited', response: good });
    await vi.advanceTimersByTimeAsync(29_000);
    expect(fetchFn).toHaveBeenCalledTimes(2); // waits the Retry-After, no faster
    await vi.advanceTimersByTimeAsync(1_000);
    expect(fetchFn).toHaveBeenCalledTimes(3);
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
      onUpdate: (s) => updates.push(s),
      fetchFn,
    });
    await vi.advanceTimersByTimeAsync(31_000);
    expect(updates.map((s) => s.error)).toEqual([null, 'offline', 'bad-response']);
    expect(updates.at(-1)?.response).toEqual(good);
    stop();
  });
});
