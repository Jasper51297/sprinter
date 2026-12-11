// @vitest-environment node
import type { RealtimeOverlay, StopUpdate, TripUpdate } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { withDeviceToken } from '../engine/select-engine.ts';
import { DataIntegrityError, type FetchLike } from './loader.ts';
import {
  checkOverlay,
  createOverlayClient,
  OVERLAY_MAX_AGE_S,
  OVERLAY_REUSE_S,
  type OverlayClientOptions,
} from './overlay.ts';

const NOW = 1_797_000_000;
const SNAPSHOT = 'tt-test-v1';
const TOKEN = 'device-token-for-tests';

const stop = (seq: number, over: Partial<StopUpdate> = {}): StopUpdate => ({
  seq,
  arrival_delay_s: null,
  departure_delay_s: null,
  actual_platform_code: null,
  skipped: false,
  ...over,
});

function overlayOf(over: Partial<RealtimeOverlay> = {}, trips?: TripUpdate[]): RealtimeOverlay {
  return {
    format_version: 1,
    as_of: NOW - 20,
    snapshot_id: SNAPSHOT,
    sources: [{ name: 'KV7', feed_timestamp: NOW - 25, fetched_at: NOW - 22 }],
    trips: trips ?? [
      {
        trip_id: 'T_IC3570@20261211',
        cancelled: false,
        stops: [stop(2, { arrival_delay_s: 300 })],
      },
    ],
    ...over,
  };
}

interface Seen {
  readonly url: string;
  readonly init: RequestInit | undefined;
}

/** 'hang' rejects only when aborted, like a real fetch; 'stuck' never settles at all. */
type Reply = Response | 'offline' | 'hang' | 'stuck';

/** A fake /api/overlay: each request takes the next reply (the last one repeats). */
function server(replies: Reply[]): { fetch: FetchLike; seen: Seen[] } {
  const seen: Seen[] = [];
  const fetchFn: FetchLike = (url, init) => {
    seen.push({ url, init });
    const reply = replies.length > 1 ? replies.shift()! : replies[0]!;
    if (reply === 'offline') {
      return Promise.reject(new TypeError('Failed to fetch'));
    }
    if (reply === 'stuck') {
      return new Promise(() => undefined);
    }
    if (reply === 'hang') {
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () =>
          reject(new DOMException('aborted', 'AbortError')),
        );
      });
    }
    return Promise.resolve(reply.clone());
  };
  return { fetch: withDeviceToken(fetchFn, TOKEN), seen };
}

const ok = (overlay: unknown, etag = '"v1"'): Response =>
  new Response(JSON.stringify(overlay), {
    status: 200,
    headers: { 'Content-Type': 'application/json', ETag: etag },
  });
const status = (code: number, headers: Record<string, string> = {}): Response =>
  new Response(code === 304 ? null : '{"detail":"x"}', { status: code, headers });

function client(fetchFn: FetchLike, over: Partial<OverlayClientOptions> = {}) {
  return createOverlayClient({ fetch: fetchFn, hasToken: true, snapshotId: SNAPSHOT, ...over });
}

describe('checkOverlay', () => {
  it('accepts a format-1 overlay as Python writes it', () => {
    const value = JSON.parse(JSON.stringify(overlayOf())) as unknown;
    expect(checkOverlay(value)).toBe(value);
  });

  it.each([
    ['not an object', []],
    ['another format', { ...overlayOf(), format_version: 2 }],
    ['as_of not a whole number', { ...overlayOf(), as_of: 1.5 }],
    ['as_of missing', { ...overlayOf(), as_of: undefined }],
    ['empty snapshot id', { ...overlayOf(), snapshot_id: '' }],
    ['trips missing', { ...overlayOf(), trips: undefined }],
    ['trip without id', overlayOf({}, [{ trip_id: '', cancelled: false, stops: [] }])],
    [
      'cancelled not a boolean',
      { ...overlayOf(), trips: [{ trip_id: 't', cancelled: 'no', stops: [] }] },
    ],
    [
      'delay as a string',
      {
        ...overlayOf(),
        trips: [{ trip_id: 't', cancelled: false, stops: [{ ...stop(1), arrival_delay_s: '60' }] }],
      },
    ],
    [
      'delay out of range',
      overlayOf({}, [
        { trip_id: 't', cancelled: false, stops: [stop(1, { departure_delay_s: 90_000 })] },
      ]),
    ],
    [
      // undefined is not null: the engine would read it as "delay known"
      'delay field missing',
      {
        ...overlayOf(),
        trips: [
          {
            trip_id: 't',
            cancelled: false,
            stops: [
              { seq: 1, departure_delay_s: null, actual_platform_code: null, skipped: false },
            ],
          },
        ],
      },
    ],
    [
      'platform code too long',
      overlayOf({}, [
        {
          trip_id: 't',
          cancelled: false,
          stops: [stop(1, { actual_platform_code: 'x'.repeat(17) })],
        },
      ]),
    ],
    [
      'negative stop sequence',
      overlayOf({}, [{ trip_id: 't', cancelled: false, stops: [stop(-1)] }]),
    ],
  ])('refuses %s', (_name, value) => {
    expect(() => checkOverlay(value)).toThrow(DataIntegrityError);
  });
});

describe('overlay client', () => {
  it('asks for the whole overlay: a plain GET with the device token, nothing about the journey', async () => {
    const api = server([ok(overlayOf())]);
    const pick = await client(api.fetch).current(NOW);
    expect(pick.status).toEqual({ kind: 'live', asOf: NOW - 20, ageS: 20, notRefreshed: null });
    expect(pick.overlay?.trips).toHaveLength(1);
    expect(api.seen).toHaveLength(1);
    const { url, init } = api.seen[0]!;
    expect(url).toBe('/api/overlay');
    expect(init?.method).toBe('GET');
    expect(init?.body).toBeUndefined();
    expect(init?.cache).toBe('no-store'); // memory only: not even the HTTP cache
    const headers = new Headers(init?.headers);
    expect(headers.get('Authorization')).toBe(`Bearer ${TOKEN}`);
    expect(headers.get('If-None-Match')).toBeNull();
  });

  it('reuses an overlay at most 60 s old without asking again', async () => {
    const api = server([ok(overlayOf())]);
    const c = client(api.fetch);
    const first = await c.current(NOW);
    const again = await c.current(NOW - 20 + OVERLAY_REUSE_S);
    expect(again.overlay).toBe(first.overlay);
    expect(again.status).toMatchObject({ kind: 'live', ageS: OVERLAY_REUSE_S });
    expect(api.seen).toHaveLength(1);
  });

  it('asks again with If-None-Match once older than 60 s; a 304 reuses the held overlay', async () => {
    const api = server([ok(overlayOf(), '"etag-1"'), status(304, { ETag: '"etag-1"' })]);
    const c = client(api.fetch);
    const first = await c.current(NOW);
    const later = NOW + 45; // as_of is now 65 s old
    const pick = await c.current(later);
    expect(api.seen).toHaveLength(2);
    expect(new Headers(api.seen[1]!.init?.headers).get('If-None-Match')).toBe('"etag-1"');
    // The same object: the engine reuses the timetable it built for it.
    expect(pick.overlay).toBe(first.overlay);
    expect(pick.status).toEqual({ kind: 'live', asOf: NOW - 20, ageS: 65, notRefreshed: null });
  });

  it('takes a newer overlay when the server has one', async () => {
    const newer = overlayOf({ as_of: NOW + 50 });
    const api = server([ok(overlayOf(), '"etag-1"'), ok(newer, '"etag-2"')]);
    const c = client(api.fetch);
    await c.current(NOW);
    const pick = await c.current(NOW + 61);
    expect(pick.overlay?.as_of).toBe(NOW + 50);
    expect(pick.status).toMatchObject({ kind: 'live', ageS: 11 });
  });

  it('ignores an overlay for another timetable snapshot', async () => {
    const api = server([ok(overlayOf({ snapshot_id: 'tt-other-v2' }))]);
    const pick = await client(api.fetch).current(NOW);
    expect(pick).toEqual({ overlay: null, status: { kind: 'planned', reason: 'mismatch' } });
  });

  it('ignores an overlay whose as_of is more than 10 minutes old', async () => {
    const api = server([ok(overlayOf({ as_of: NOW - OVERLAY_MAX_AGE_S - 1 }))]);
    const pick = await client(api.fetch).current(NOW);
    expect(pick).toEqual({ overlay: null, status: { kind: 'planned', reason: 'stale' } });
    // Exactly 10 minutes is still used.
    const edge = server([ok(overlayOf({ as_of: NOW - OVERLAY_MAX_AGE_S }))]);
    expect((await client(edge.fetch).current(NOW)).status.kind).toBe('live');
  });

  it('ignores an overlay far in the future (the phone clock is wrong)', async () => {
    const api = server([ok(overlayOf({ as_of: NOW + OVERLAY_MAX_AGE_S + 1 }))]);
    expect((await client(api.fetch).current(NOW)).status).toEqual({
      kind: 'planned',
      reason: 'unavailable',
    });
  });

  it('plans with planned times when the server does not answer within the timeout', async () => {
    const api = server(['hang']);
    const started = performance.now();
    const pick = await client(api.fetch, { timeoutMs: 30 }).current(NOW);
    expect(pick).toEqual({ overlay: null, status: { kind: 'planned', reason: 'timeout' } });
    expect(performance.now() - started).toBeLessThan(2000);
    expect(api.seen[0]!.init?.signal?.aborted).toBe(true);
    // Even a fetch that ignores the abort signal cannot hold the search up.
    const stuck = await client(server(['stuck']).fetch, { timeoutMs: 30 }).current(NOW);
    expect(stuck.status).toEqual({ kind: 'planned', reason: 'timeout' });
  });

  it.each([
    ['503 (no overlay yet)', status(503), 'unavailable'],
    ['500', status(500), 'unavailable'],
    ['offline', 'offline' as const, 'offline'],
    ['invalid JSON', new Response('{not json', { status: 200 }), 'unavailable'],
    ['invalid data', ok({ ...overlayOf(), trips: 'none' }), 'unavailable'],
    ['401', status(401), 'refused'],
  ])('%s: planned times, never a failed search', async (_name, reply, reason) => {
    const pick = await client(server([reply]).fetch).current(NOW);
    expect(pick).toEqual({ overlay: null, status: { kind: 'planned', reason } });
  });

  it('uses the held overlay, marked "not refreshed", when a refresh fails', async () => {
    const api = server([ok(overlayOf()), 'offline']);
    const c = client(api.fetch);
    const first = await c.current(NOW);
    const pick = await c.current(NOW + 120);
    expect(pick.overlay).toBe(first.overlay);
    expect(pick.status).toEqual({
      kind: 'live',
      asOf: NOW - 20,
      ageS: 140,
      notRefreshed: 'offline',
    });
    // Once it is more than 10 minutes old it is no longer used.
    expect((await c.current(NOW + OVERLAY_MAX_AGE_S)).status).toEqual({
      kind: 'planned',
      reason: 'offline',
    });
  });

  it('asks no more after a 401 (the token is read once per session)', async () => {
    const api = server([status(401)]);
    const c = client(api.fetch);
    await c.current(NOW);
    expect(await c.current(NOW + 3600)).toEqual({
      overlay: null,
      status: { kind: 'planned', reason: 'refused' },
    });
    expect(api.seen).toHaveLength(1);
  });

  it('waits for Retry-After after a 429', async () => {
    const api = server([
      status(429, { 'Retry-After': '900' }),
      ok(overlayOf({ as_of: NOW + 890 })),
    ]);
    const c = client(api.fetch);
    expect((await c.current(NOW)).status).toEqual({ kind: 'planned', reason: 'refused' });
    expect((await c.current(NOW + 899)).status).toEqual({ kind: 'planned', reason: 'refused' });
    expect(api.seen).toHaveLength(1);
    expect((await c.current(NOW + 900)).status.kind).toBe('live');
    expect(api.seen).toHaveLength(2);
  });

  it('asks nothing without a device token', async () => {
    const api = server([ok(overlayOf())]);
    const pick = await client(api.fetch, { hasToken: false }).current(NOW);
    expect(pick.status).toEqual({ kind: 'planned', reason: 'no-token' });
    expect(api.seen).toHaveLength(0);
  });

  it('shares one request between searches that start together', async () => {
    const api = server([ok(overlayOf())]);
    const c = client(api.fetch);
    const [a, b] = await Promise.all([c.current(NOW), c.current(NOW)]);
    expect(a.overlay).toBe(b.overlay);
    expect(api.seen).toHaveLength(1);
  });
});
