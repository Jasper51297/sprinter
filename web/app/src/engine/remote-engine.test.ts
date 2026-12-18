// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BEST_BET, SAMPLE, SAMPLE_NOW, SAMPLE_STATUS, STATIONS } from '../test/fixtures.ts';
import type { AppEngine } from './api.ts';
import { ApiFailure, createHttp, failureText } from './http.ts';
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

/** An engine whose fetch answers with `replies` in turn; `online` and the account can change. */
function engineWith(
  replies: Reply[],
  options: { online?: boolean; account?: () => string | null } = {},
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
    fetch: fetchMock as unknown as typeof fetch,
    online: () => options.online ?? true,
    ...(options.account === undefined ? {} : { account: options.account }),
  });
  return { engine: createRemoteEngine(http), calls, fetchMock };
}

const REQUEST = {
  from: 'stoparea:17964',
  to: 'stoparea:17843',
  departAfter: SAMPLE.query.departAfter,
  windowS: 3600,
  maxTransfers: 3,
  profileId: 'running',
} as const;

const REESTIMATE = {
  complexIdx: 104,
  fromPlatformIdx: 670,
  toPlatformCode: '12',
  inboundTripIdx: 3699,
  onwardTripIdx: 12870,
  at: SAMPLE_NOW + 300,
  profileId: 'running',
  snapshotId: SAMPLE.snapshotId,
} as const;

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
  it('asks for status and stations same-origin, with no token (the cookie), never cached', async () => {
    const { engine, calls } = engineWith([json(SAMPLE_STATUS), json(STATIONS)]);
    expect(await engine.status()).toEqual(SAMPLE_STATUS);
    expect(await engine.stations()).toEqual(STATIONS);
    expect(calls.map((c) => [c.init.method, c.url])).toEqual([
      ['GET', '/api/status'],
      ['GET', '/api/station-options'],
    ]);
    for (const { init } of calls) {
      expect(new Headers(init.headers).get('Authorization')).toBeNull();
      expect(new Headers(init.headers).get('Content-Type')).toBeNull();
      expect(init.cache).toBe('no-store');
      expect(init.credentials).toBe('same-origin');
      expect(init.redirect).toBe('error');
      expect(init.referrerPolicy).toBe('no-referrer');
      expect(init.body).toBeUndefined();
    }
  });

  it('sends the journey and the profile id in the POST body, never in the URL', async () => {
    const { engine, calls } = engineWith([json(SAMPLE)]);
    expect(await engine.search(REQUEST)).toEqual(SAMPLE);
    expect(calls[0]!.url).toBe('/api/search');
    expect(calls[0]!.init.method).toBe('POST');
    expect(new Headers(calls[0]!.init.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(calls[0]!.init.body as string)).toEqual(REQUEST);
  });

  it("re-estimates with the search's snapshot id; null means no estimate", async () => {
    const estimate = SAMPLE.result.aggressive[BEST_BET]!.legs.find((l) => l.kind === 'transfer');
    const needed = estimate?.kind === 'transfer' ? estimate.needed : null;
    const { engine, calls } = engineWith([json(needed), json(null)]);
    expect(await engine.reestimate(REESTIMATE)).toEqual(needed);
    expect(await engine.reestimate(REESTIMATE)).toBeNull();
    expect(calls[0]!.url).toBe('/api/reestimate');
    expect(JSON.parse(calls[0]!.init.body as string)).toEqual(REESTIMATE);
  });
});

describe('remote engine: the account this tab expects', () => {
  it('names the signed-in account in X-Sprinter-Account, read for every request', async () => {
    let account: string | null = 'acct0001abcdefghijklmnop';
    const { engine, calls } = engineWith([json(SAMPLE_STATUS)], { account: () => account });
    await engine.status();
    account = null; // signed out
    await engine.status();
    expect(calls.map((c) => new Headers(c.init.headers).get('X-Sprinter-Account'))).toEqual([
      'acct0001abcdefghijklmnop',
      null,
    ]);
  });

  it('409 account-changed: another tab changed the account', async () => {
    const e = await failure(search, [
      problem(409, 'the session is another account', 'account-changed'),
    ]);
    expect(e.kind).toBe('account-changed');
    expect(e.message).toMatch(/Another tab or window changed the account/);
  });
});

describe('remote engine: every failure becomes a plain message', () => {
  it.each([
    [
      401,
      problem(401, 'signed out', 'signed-out'),
      'signed-out',
      'You are signed out. Sign in again.',
    ],
    [
      403,
      problem(403, 'cross-origin request refused', 'cross-origin'),
      'forbidden',
      'Your Sprinter server refused this request: the app is open at an address the server does not expect (SPRINTER_PUBLIC_ORIGIN).',
    ],
    [
      429,
      problem(429, 'too many searches; wait a moment', 'rate-limited', { 'Retry-After': '12' }),
      'rate-limited',
      'Too many requests: try again in 12 s.',
    ],
    [
      429,
      problem(429, 'too many failed attempts', 'too-many-attempts', { 'Retry-After': '900' }),
      'locked-out',
      'Too many failed attempts: try again in 15 min.',
    ],
    [
      403,
      problem(403, 'a recovery session can only add a passkey', 'recovery-only'),
      'refused',
      'This recovery session can only add a new passkey.',
    ],
    [
      403,
      problem(403, 'confirm with your passkey first', 'step-up-required'),
      'step-up-required',
      'Confirm with your passkey first.',
    ],
    [
      415,
      problem(415, 'state-changing requests must be application/json', 'unsupported-media-type'),
      'server',
      'Your Sprinter server refused the format of this request (HTTP 415). Reload the app.',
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
      'Your Sprinter server is busy. Try again in a moment.',
    ],
    [
      503,
      problem(503, 'what was learned is being worked out', 'calibration-pending', {
        'Retry-After': '2',
      }),
      'calibration-pending',
      'Your Sprinter server is still working out what it learned from your outcomes.',
    ],
    [
      507,
      problem(507, "the server's storage is full", 'storage-full'),
      'storage-full',
      "Your Sprinter server's storage is full: nothing more can be stored. Tell its admin.",
    ],
    [
      409,
      problem(409, 'at most 10 passkeys', 'passkey-limit'),
      'conflict',
      'An account holds at most 10 passkeys: remove one first.',
    ],
    [
      400,
      problem(400, 'the passkey request expired; start again', 'challenge-expired'),
      'invalid',
      'The passkey request expired. Tap the button to start again.',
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
    const withoutModes: Record<string, unknown> = { ...STATIONS[0]! };
    delete withoutModes['modes'];
    const noModes = await failure((engine) => engine.stations(), [json([withoutModes])]);
    expect(noModes.kind).toBe('bad-response');
    const badModes = await failure(
      (engine) => engine.stations(),
      [json([{ ...STATIONS[0]!, modes: [1] }])],
    );
    expect(badModes.kind).toBe('bad-response');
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
