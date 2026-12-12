// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { SAMPLE, SAMPLE_STATUS, STATIONS, TOKEN } from '../test/fixtures.ts';
import type { AppEngine } from './api.ts';
import { ApiFailure, createHttp, failureText, STORAGE_TEXT } from './http.ts';
import { createRemoteEngine } from './remote-engine.ts';

type Reply = Response | Error | ((init: RequestInit) => Promise<Response>);

interface Call {
  readonly url: string;
  readonly init: RequestInit;
}

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function problem(status: number, detail: string, code?: string, headers = {}): Response {
  return json({ detail, ...(code === undefined ? {} : { code }) }, status, headers);
}

/** An engine whose fetch answers with `replies` in turn; `token` and `online` can change. */
function engineWith(
  replies: Reply[],
  options: { token?: () => string | null; online?: boolean } = {},
) {
  const calls: Call[] = [];
  const fetchMock = vi.fn((url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init: init ?? {} });
    const reply = replies.length > 1 ? replies.shift()! : replies[0]!;
    if (reply instanceof Error) {
      return Promise.reject(reply);
    }
    return typeof reply === 'function' ? reply(init ?? {}) : Promise.resolve(reply.clone());
  });
  const http = createHttp({
    token: async () => (options.token ?? (() => TOKEN))(),
    fetch: fetchMock as unknown as typeof fetch,
    online: () => options.online ?? true,
  });
  return { engine: createRemoteEngine(http), calls, fetchMock };
}

const REQUEST = {
  from: 'stoparea:17964',
  to: 'stoparea:17843',
  departAfter: SAMPLE.query.departAfter,
  windowS: 3600,
  maxTransfers: 3,
  profile: DEFAULT_PROFILES.running,
};

const REESTIMATE = {
  complexIdx: 104,
  fromPlatformIdx: 670,
  toPlatformCode: '12',
  inboundTripIdx: 3699,
  onwardTripIdx: 12870,
  at: SAMPLE.query.departAfter,
  profile: DEFAULT_PROFILES.running,
  snapshotId: SAMPLE.snapshotId,
};

async function failure(
  run: (engine: AppEngine) => Promise<unknown>,
  replies: Reply[],
  online = true,
) {
  const { engine } = engineWith(replies, { online });
  try {
    await run(engine);
  } catch (e) {
    expect(e).toBeInstanceOf(ApiFailure);
    return e as ApiFailure;
  }
  throw new Error('expected a failure');
}

const search = (engine: AppEngine) => engine.search(REQUEST);

afterEach(() => {
  vi.useRealTimers();
});

describe('remote engine: requests', () => {
  it('asks for status and stations with the device token, same-origin, never cached', async () => {
    const { engine, calls } = engineWith([json(SAMPLE_STATUS), json(STATIONS)]);
    expect(await engine.status()).toEqual(SAMPLE_STATUS);
    expect(await engine.stations()).toEqual(STATIONS);
    expect(calls.map((c) => [c.init.method, c.url])).toEqual([
      ['GET', '/api/status'],
      ['GET', '/api/station-options'],
    ]);
    for (const { init } of calls) {
      expect(new Headers(init.headers).get('Authorization')).toBe(`Bearer ${TOKEN}`);
      expect(init.cache).toBe('no-store');
      expect(init.credentials).toBe('same-origin');
      expect(init.referrerPolicy).toBe('no-referrer');
      expect(init.body).toBeUndefined();
    }
  });

  it('sends the journey and the profile in the POST body, never in the URL', async () => {
    const { engine, calls } = engineWith([json(SAMPLE)]);
    expect(await engine.search(REQUEST)).toEqual(SAMPLE);
    expect(calls[0]!.url).toBe('/api/search');
    expect(calls[0]!.init.method).toBe('POST');
    expect(new Headers(calls[0]!.init.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(calls[0]!.init.body as string)).toEqual(REQUEST);
  });

  it("re-estimates with the search's snapshot id; null means no estimate", async () => {
    const estimate = SAMPLE.result.aggressive[0]!.legs.find((l) => l.kind === 'transfer');
    const needed = estimate?.kind === 'transfer' ? estimate.needed : null;
    const { engine, calls } = engineWith([json(needed), json(null)]);
    expect(await engine.reestimate(REESTIMATE)).toEqual(needed);
    expect(await engine.reestimate(REESTIMATE)).toBeNull();
    expect(calls[0]!.url).toBe('/api/reestimate');
    expect(JSON.parse(calls[0]!.init.body as string)).toEqual(REESTIMATE);
  });

  it('uses a new token on the very next request (no reload)', async () => {
    let token: string | null = 'first-token-0123456789';
    const { engine, calls } = engineWith([json(SAMPLE_STATUS)], { token: () => token });
    await engine.status();
    token = 'second-token-0123456789';
    await engine.status();
    expect(calls.map((c) => new Headers(c.init.headers).get('Authorization'))).toEqual([
      'Bearer first-token-0123456789',
      'Bearer second-token-0123456789',
    ]);
  });

  it('sends nothing without a device token', async () => {
    const { engine, fetchMock } = engineWith([json(SAMPLE_STATUS)], { token: () => null });
    await expect(engine.status()).rejects.toMatchObject({
      kind: 'no-token',
      message: 'No device token: enter it in Settings.',
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('remote engine: every failure becomes a plain message', () => {
  it.each([
    [401, problem(401, 'unauthorised'), 'refused', 'Device token refused: check it in Settings.'],
    [
      403,
      problem(403, 'cross-origin request refused'),
      'forbidden',
      'Your Sprinter server refused this request: the app is open at an address the server does not expect (SPRINTER_PUBLIC_ORIGIN).',
    ],
    [
      429,
      problem(429, 'too many searches; wait a moment', 'rate-limited', { 'Retry-After': '12' }),
      'rate-limited',
      'Too many searches: try again in 12 s.',
    ],
    [
      429,
      problem(429, 'too many failed attempts', undefined, { 'Retry-After': '900' }),
      'locked-out',
      'Too many refused device tokens: try again in 15 min.',
    ],
    [
      503,
      problem(503, 'no timetable yet', 'no-data', { 'Retry-After': '60' }),
      'unavailable',
      'Your Sprinter server has no timetable yet. Its worker builds one when it first starts; try again in a few minutes.',
    ],
    [
      503,
      problem(503, 'the routing engine is starting', 'warming-up', { 'Retry-After': '5' }),
      'unavailable',
      'Your Sprinter server is starting its routing engine. Try again in a few seconds.',
    ],
    [
      503,
      problem(503, 'the server is busy; try again shortly', 'busy', { 'Retry-After': '2' }),
      'unavailable',
      'Your Sprinter server is busy with other searches. Try again in a moment.',
    ],
    [
      503,
      problem(503, 'the timetable could not be loaded', 'failed'),
      'unavailable',
      'Your Sprinter server cannot answer: the timetable could not be loaded.',
    ],
    [
      503,
      problem(503, 'not configured'),
      'unavailable',
      'Your Sprinter server cannot answer: not configured.',
    ],
    [
      502,
      new Response('<html>Bad Gateway</html>', { status: 502 }),
      'no-connection',
      'No connection to your Sprinter server. The proxy in front of it got no answer.',
    ],
    [
      422,
      problem(422, 'the current timetable has no station with this id', 'unknown-station'),
      'invalid',
      'That station is not in the timetable on your server. Choose the stations again.',
    ],
    [
      422,
      json(
        { detail: 'invalid request', code: 'invalid-request', fields: ['body.profile.alightS'] },
        422,
      ),
      'invalid',
      'Your Sprinter server refused the request: invalid request (body.profile.alightS).',
    ],
    [
      422,
      problem(422, 'flat pace out of range', 'invalid-profile'),
      'invalid',
      'Your Sprinter server refused the profile: flat pace out of range.',
    ],
    [
      413,
      problem(413, 'body too large', 'body-too-large'),
      'too-large',
      'Too large for your Sprinter server.',
    ],
    [
      500,
      problem(500, 'the search failed', 'failed'),
      'server',
      'Your Sprinter server had a problem (HTTP 500).',
    ],
    [
      404,
      problem(404, 'Not Found'),
      'server',
      'Your Sprinter server does not offer this request. Is it older than the app?',
    ],
  ])('%i: %s', async (status, reply, kind, message) => {
    const e = await failure(search, [reply as Response]);
    expect({ status: e.status, kind: e.kind, message: e.message }).toEqual({
      status,
      kind,
      message,
    });
  });

  it('409 on a re-estimate: the timetable changed since the search', async () => {
    const e = await failure(
      (engine) => engine.reestimate(REESTIMATE),
      [problem(409, 'the timetable has changed; search again', 'snapshot-changed')],
    );
    expect(e.kind).toBe('snapshot-changed');
    expect(e.message).toBe(
      'The timetable on your server was updated after this search. Search again.',
    );
  });

  it('keeps the Retry-After for the screens', async () => {
    const e = await failure(search, [
      problem(429, 'too many searches', 'rate-limited', { 'Retry-After': '7' }),
    ]);
    expect(e.retryAfterS).toBe(7);
    expect(e.code).toBe('rate-limited');
  });

  it('a network failure: no connection to your Sprinter server', async () => {
    const e = await failure(search, [new TypeError('Failed to fetch')]);
    expect(e.kind).toBe('no-connection');
    expect(e.message).toBe('No connection to your Sprinter server.');
  });

  it('a network failure while the phone is offline says so', async () => {
    const e = await failure(search, [new TypeError('Failed to fetch')], false);
    expect(e.kind).toBe('offline');
    expect(e.message).toBe('Offline: Sprinter needs a connection to your server.');
  });

  it('a timeout: no connection, with how long it waited', async () => {
    vi.useFakeTimers();
    const never = (init: RequestInit) =>
      new Promise<Response>((_, reject) => {
        init.signal?.addEventListener('abort', () =>
          reject(new DOMException('aborted', 'AbortError')),
        );
      });
    const { engine } = engineWith([never]);
    const pending = engine.status().catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(15_000);
    const e = (await pending) as ApiFailure;
    expect(e.kind).toBe('timeout');
    expect(e.message).toBe('No connection to your Sprinter server. It did not answer within 15 s.');
  });

  it('a phone storage that does not give the token ends the request in time, sending nothing', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn();
    const http = createHttp({
      token: () => new Promise<string | null>(() => undefined), // storage never answers
      fetch: fetchMock as unknown as typeof fetch,
      online: () => true,
    });
    const pending = createRemoteEngine(http)
      .status()
      .catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(15_000);
    const e = (await pending) as ApiFailure;
    expect(e.kind).toBe('storage');
    expect(e.message).toBe(STORAGE_TEXT);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('a storage error while reading the token is a storage failure, not a crash', async () => {
    const http = createHttp({
      token: () => Promise.reject(new Error('InvalidStateError')),
      fetch: vi.fn() as unknown as typeof fetch,
      online: () => true,
    });
    await expect(createRemoteEngine(http).status()).rejects.toMatchObject({ kind: 'storage' });
  });

  it('searches wait longer than other requests (the server may be warming up)', async () => {
    vi.useFakeTimers();
    let aborted = false;
    const slow = (init: RequestInit) =>
      new Promise<Response>((resolve, reject) => {
        init.signal?.addEventListener('abort', () => {
          aborted = true;
          reject(new DOMException('aborted', 'AbortError'));
        });
        setTimeout(() => resolve(json(SAMPLE)), 25_000);
      });
    const { engine } = engineWith([slow]);
    const pending = engine.search(REQUEST);
    await vi.advanceTimersByTimeAsync(25_000);
    expect(await pending).toEqual(SAMPLE);
    expect(aborted).toBe(false);
  });

  it('an answer that is not JSON, or not the expected shape, is refused', async () => {
    const notJson = await failure(search, [new Response('<html></html>', { status: 200 })]);
    expect(notJson.kind).toBe('bad-response');
    expect(notJson.message).toBe('Your Sprinter server sent an answer the app cannot read.');
    const wrongShape = await failure(search, [json({ ...SAMPLE, result: null })]);
    expect(wrongShape.kind).toBe('bad-response');
    const badStatus = await failure((engine) => engine.status(), [json({ snapshotId: 1 })]);
    expect(badStatus.kind).toBe('bad-response');
    const badStations = await failure((engine) => engine.stations(), [json([{ id: 1 }])]);
    expect(badStations.kind).toBe('bad-response');
    const badEstimate = await failure((engine) => engine.reestimate(REESTIMATE), [json({ s: 1 })]);
    expect(badEstimate.kind).toBe('bad-response');
  });

  it('never echoes more than a short server detail', async () => {
    const e = await failure(search, [problem(503, 'x'.repeat(500))]);
    expect(e.message.length).toBeLessThan(260);
  });

  it('failureText gives a message for anything thrown', () => {
    expect(failureText(new ApiFailure('server', 'Plain words.'))).toBe('Plain words.');
    expect(failureText(new Error('internal detail'))).toBe(
      'Something went wrong in the app. Try again.',
    );
  });
});
