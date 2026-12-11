/**
 * The realtime overlay (delays, cancellations, skipped stops, platform changes) for searches.
 *
 * Runs inside the engine worker, next to the engine: the overlay (0.5–2 MB) never crosses the
 * worker boundary, and the engine keeps its per-overlay timetable between searches that use the
 * same overlay object.
 *
 * - **When it is fetched.** Before each search. An overlay held in memory is reused without a
 *   request while it is at most 60 s old (by its own `as_of`) and the server confirmed it within
 *   the last 60 s. Otherwise `GET /api/overlay` with the device token, as a conditional GET
 *   (If-None-Match) with a 3 s timeout. A 304 keeps the held overlay.
 * - **Privacy.** The request is the whole overlay: a GET without parameters, nothing about the
 *   journey.
 * - **Checks.** The shape and value ranges are validated before use (like `checkManifest`). The
 *   overlay is used only when its `snapshot_id` is the loaded timetable's and its `as_of` is at
 *   most 10 minutes old (and not more than 10 minutes in the future: the phone's clock would be
 *   wrong). Otherwise the search uses planned times, and says why.
 * - **Never blocks a search.** Offline, timeout, 401/429, 503, any other HTTP error or invalid
 *   data: an overlay already held that still passes the checks is used and marked "not
 *   refreshed"; without one, planned times.
 * - **Memory only.** Overlays go stale within minutes, so they are never written to Cache
 *   Storage, IndexedDB or the browser's HTTP cache (`cache: 'no-store'`).
 * - **Refused token.** The worker reads the device token once, when it starts, so after a 401 it
 *   asks no more for this session (each attempt would count towards the server's lockout). A
 *   429 is respected for its Retry-After.
 */
import type { RealtimeOverlay } from '@sprinter/contracts';
import type { Epoch, Seconds } from '@sprinter/engine';
import type { PlannedReason, RealtimeStatus } from '../engine/api.ts';
import { DATA_URLS, DataIntegrityError, type FetchLike } from './loader.ts';

/** Reuse a held overlay without asking the server while it is at most this old. */
export const OVERLAY_REUSE_S: Seconds = 60;
/** Never plan with an overlay whose `as_of` is older than this. */
export const OVERLAY_MAX_AGE_S: Seconds = 600;
/** How long a search waits for the overlay before planning with planned times. */
export const OVERLAY_TIMEOUT_MS = 3000;
/** Wait after a 429 without a usable Retry-After header. */
const DEFAULT_RETRY_AFTER_S: Seconds = 60;
const TIMED_OUT: unique symbol = Symbol('overlay timeout');

// Bounds from the Python contract (sprinter_contracts.realtime / common).
const MIN_DELAY_S = -3600;
const MAX_DELAY_S = 86400;
const MAX_EPOCH = 2 ** 32 - 1;
const MAX_PLATFORM_CODE = 16;

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const isInt = (v: unknown, min: number, max: number): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= min && v <= max;
const isDelay = (v: unknown): boolean => v === null || isInt(v, MIN_DELAY_S, MAX_DELAY_S);
const isPlatformCode = (v: unknown): boolean =>
  v === null || (typeof v === 'string' && v.length >= 1 && v.length <= MAX_PLATFORM_CODE);

/**
 * Checks every field the engine reads (`RealtimeOverlay`, format 1). Python writes all fields,
 * defaults included, so a missing one is an error: the engine must never see `undefined` where
 * the contract says `null`.
 */
export function checkOverlay(value: unknown): RealtimeOverlay {
  const bad = (what: string): DataIntegrityError =>
    new DataIntegrityError(`realtime overlay: ${what}`);
  if (!isObj(value) || value['format_version'] !== 1) {
    throw bad('not a format-1 overlay');
  }
  if (!isInt(value['as_of'], 0, MAX_EPOCH)) {
    throw bad('missing or invalid as_of');
  }
  if (typeof value['snapshot_id'] !== 'string' || value['snapshot_id'] === '') {
    throw bad('missing snapshot_id');
  }
  if (!Array.isArray(value['sources']) || !Array.isArray(value['trips'])) {
    throw bad('missing sources or trips');
  }
  for (const trip of value['trips'] as unknown[]) {
    if (
      !isObj(trip) ||
      typeof trip['trip_id'] !== 'string' ||
      trip['trip_id'] === '' ||
      typeof trip['cancelled'] !== 'boolean' ||
      !Array.isArray(trip['stops'])
    ) {
      throw bad('bad trip update');
    }
    for (const stop of trip['stops'] as unknown[]) {
      if (
        !isObj(stop) ||
        !isInt(stop['seq'], 0, Number.MAX_SAFE_INTEGER) ||
        !isDelay(stop['arrival_delay_s']) ||
        !isDelay(stop['departure_delay_s']) ||
        !isPlatformCode(stop['actual_platform_code']) ||
        typeof stop['skipped'] !== 'boolean'
      ) {
        throw bad('bad stop update');
      }
    }
  }
  return value as unknown as RealtimeOverlay;
}

/** What a search should use: an overlay (or none) and the status to show for it. */
export interface OverlayPick {
  /** null = plan with planned times. */
  readonly overlay: RealtimeOverlay | null;
  readonly status: RealtimeStatus;
}

export interface OverlaySource {
  /** The overlay for a search starting at `now` (UTC epoch seconds). Never rejects. */
  current(now: Epoch): Promise<OverlayPick>;
}

export interface OverlayClientOptions {
  /** Fetch that already carries the device token (see `withDeviceToken`). */
  readonly fetch: FetchLike;
  /** False when this phone has no device token: nothing is requested. */
  readonly hasToken: boolean;
  /** The loaded timetable snapshot; overlays for any other snapshot are ignored. */
  readonly snapshotId: string;
  readonly timeoutMs?: number;
}

type Fetched =
  | { readonly kind: 'overlay'; readonly etag: string | null; readonly overlay: RealtimeOverlay }
  | { readonly kind: 'not-modified' }
  | { readonly kind: 'failed'; readonly reason: PlannedReason; readonly blockS?: Seconds };

interface Held {
  readonly overlay: RealtimeOverlay;
  readonly etag: string | null;
  /** When the server last confirmed this overlay (200 or 304), by the caller's clock. */
  checkedAt: Epoch;
}

const planned = (reason: PlannedReason): OverlayPick => ({
  overlay: null,
  status: { kind: 'planned', reason },
});

function retryAfterS(res: Response): Seconds {
  const value = res.headers.get('Retry-After')?.trim() ?? '';
  return /^\d{1,6}$/.test(value) ? Number(value) : DEFAULT_RETRY_AFTER_S;
}

export function createOverlayClient(options: OverlayClientOptions): OverlaySource {
  const timeoutMs = options.timeoutMs ?? OVERLAY_TIMEOUT_MS;
  let held: Held | null = null;
  let blockedUntil = -Infinity;
  let pending: Promise<Fetched> | null = null;

  /** Is this overlay usable at `now`? `notRefreshed` marks an overlay used after a failed refresh. */
  const judge = (
    overlay: RealtimeOverlay,
    now: Epoch,
    notRefreshed: PlannedReason | null,
  ): OverlayPick => {
    if (overlay.snapshot_id !== options.snapshotId) {
      return planned('mismatch');
    }
    const age = now - overlay.as_of;
    if (age > OVERLAY_MAX_AGE_S) {
      return planned('stale');
    }
    if (age < -OVERLAY_MAX_AGE_S) {
      return planned('unavailable'); // the phone's clock disagrees with the server's
    }
    return {
      overlay,
      status: { kind: 'live', asOf: overlay.as_of, ageS: Math.max(0, age), notRefreshed },
    };
  };

  /** After a failed refresh: the held overlay if it is still usable, else planned times. */
  const fallback = (now: Epoch, reason: PlannedReason): OverlayPick => {
    const pick = held === null ? null : judge(held.overlay, now, reason);
    return pick?.overlay != null ? pick : planned(reason);
  };

  const request = async (): Promise<Fetched> => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    // A hard deadline: the search goes on even if a fetch ignored the abort signal.
    const deadline = new Promise<typeof TIMED_OUT>((resolve) => {
      timer = setTimeout(() => {
        controller.abort();
        resolve(TIMED_OUT);
      }, timeoutMs);
    });
    try {
      const headers = new Headers();
      if (held?.etag != null) {
        headers.set('If-None-Match', held.etag);
      }
      const res = await Promise.race([
        options.fetch(DATA_URLS.overlay, {
          method: 'GET',
          headers,
          cache: 'no-store',
          credentials: 'same-origin',
          signal: controller.signal,
        }),
        deadline,
      ]);
      if (res === TIMED_OUT) {
        return { kind: 'failed', reason: 'timeout' };
      }
      if (res.status === 304) {
        return held === null ? { kind: 'failed', reason: 'unavailable' } : { kind: 'not-modified' };
      }
      if (res.status === 401) {
        return { kind: 'failed', reason: 'refused', blockS: Infinity };
      }
      if (res.status === 429) {
        return { kind: 'failed', reason: 'refused', blockS: retryAfterS(res) };
      }
      if (!res.ok) {
        return { kind: 'failed', reason: 'unavailable' };
      }
      let value: unknown;
      try {
        value = await Promise.race([res.json() as Promise<unknown>, deadline]);
      } catch {
        return { kind: 'failed', reason: controller.signal.aborted ? 'timeout' : 'unavailable' };
      }
      if (value === TIMED_OUT) {
        return { kind: 'failed', reason: 'timeout' };
      }
      try {
        return { kind: 'overlay', etag: res.headers.get('ETag'), overlay: checkOverlay(value) };
      } catch {
        return { kind: 'failed', reason: 'unavailable' };
      }
    } catch {
      return { kind: 'failed', reason: controller.signal.aborted ? 'timeout' : 'offline' };
    } finally {
      clearTimeout(timer);
    }
  };

  return {
    async current(now: Epoch): Promise<OverlayPick> {
      if (!options.hasToken) {
        return planned('no-token');
      }
      if (
        held !== null &&
        now - held.overlay.as_of <= OVERLAY_REUSE_S &&
        now - held.checkedAt <= OVERLAY_REUSE_S
      ) {
        const pick = judge(held.overlay, now, null);
        if (pick.overlay !== null) {
          return pick;
        }
      }
      if (now < blockedUntil) {
        return fallback(now, 'refused');
      }
      // Two searches at once share one request.
      pending ??= request().finally(() => {
        pending = null;
      });
      const got = await pending;
      switch (got.kind) {
        case 'not-modified':
          if (held === null) {
            return planned('unavailable');
          }
          held.checkedAt = now;
          return judge(held.overlay, now, null);
        case 'overlay':
          held = { overlay: got.overlay, etag: got.etag, checkedAt: now };
          return judge(got.overlay, now, null);
        case 'failed':
          if (got.blockS !== undefined) {
            blockedUntil = now + got.blockS;
          }
          return fallback(now, got.reason);
      }
    },
  };
}
