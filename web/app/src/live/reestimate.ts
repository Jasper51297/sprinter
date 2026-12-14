/**
 * Live mode's re-estimate after a platform change (`POST /api/reestimate`), tried again when it
 * fails for a reason that may pass:
 *
 * - offline, no connection, timeout, a server error or an unreadable answer: after 5 s, then 10,
 *   20, 40 and at most 60 s; and at once when the phone comes back online;
 * - 429 and 503 with `Retry-After` (rate limit, busy, warming up): after the seconds it asks for;
 * - never after a refusal (signed out, a step-up or anything else refused), a lockout, 409 (the
 *   timetable changed: a new search is needed) or 422.
 *
 * The state says whether and when it tries again, so the screen can say so.
 */
import type { ReestimateRequest } from '@sprinter/contracts';
import { useEffect, useState } from 'react';
import type { AppEngine, Epoch } from '../engine/api.ts';
import { ApiFailure, failureText, type FailureKind } from '../engine/http.ts';
import { t } from '../i18n/index.ts';

export const FIRST_RETRY_MS = 5_000;
export const MAX_RETRY_MS = 60_000;
/** The longest `Retry-After` followed; a longer one is capped. */
const MAX_HINTED_MS = 5 * 60_000;

const FINAL: ReadonlySet<FailureKind> = new Set([
  'signed-out',
  'step-up-required',
  'refused',
  'forbidden',
  'locked-out',
  'snapshot-changed',
  'invalid',
  'too-large',
  'not-found',
  'log-full',
  'conflict',
  'passkey',
]);

/** Milliseconds until the next try after `failure` (attempts so far: `attempt`); null: none. */
export function retryDelayMs(failure: ApiFailure, attempt: number): number | null {
  if (FINAL.has(failure.kind)) {
    return null;
  }
  if (failure.retryAfterS !== null) {
    return Math.min(MAX_HINTED_MS, failure.retryAfterS * 1000);
  }
  return Math.min(MAX_RETRY_MS, FIRST_RETRY_MS * 2 ** attempt);
}

export interface ReestimateState {
  /** The platform code this answer is for. */
  readonly code: string;
  /** The server's estimate; null when there is none (no path there, or a failure). */
  readonly neededS: number | null;
  /** That estimate's movement (along the platforms plus the path), recorded with an outcome. */
  readonly movementS: number | null;
  readonly problem: ApiFailure | null;
  /** When the next try starts (the screen's clock); null when none is planned. */
  readonly retryAt: Epoch | null;
}

const asFailure = (e: unknown): ApiFailure =>
  e instanceof ApiFailure ? e : new ApiFailure('server', () => failureText(e));

/**
 * The re-estimate for `request` (null: no platform change), with retries as described above.
 * `now` is the screen's clock, used only to say when the next try starts.
 */
export function useReestimate(
  engine: AppEngine,
  request: ReestimateRequest | null,
  now: () => Epoch,
): ReestimateState | null {
  const [state, setState] = useState<ReestimateState | null>(null);
  // The request object is rebuilt on every render; its content decides when to ask again.
  const key = request === null ? null : JSON.stringify(request);
  useEffect(() => {
    if (request === null) {
      return undefined;
    }
    const code = request.toPlatformCode;
    let cancelled = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let waiting = false;
    const run = async (): Promise<void> => {
      waiting = false;
      clearTimeout(timer);
      try {
        const estimate = await engine.reestimate(request);
        if (!cancelled) {
          const b = estimate?.breakdown;
          setState({
            code,
            neededS: estimate?.seconds ?? null,
            movementS: b === undefined ? null : b.onPlatform + b.horizontal + b.vertical,
            problem: null,
            retryAt: null,
          });
        }
      } catch (e) {
        if (cancelled) {
          return;
        }
        const failure = asFailure(e);
        const delay = retryDelayMs(failure, attempt);
        attempt += 1;
        setState({
          code,
          neededS: null,
          movementS: null,
          problem: failure,
          retryAt: delay === null ? null : now() + delay / 1000,
        });
        if (delay !== null) {
          waiting = true;
          timer = setTimeout(() => void run(), delay);
        }
      }
    };
    const online = (): void => {
      if (waiting) {
        void run();
      }
    };
    window.addEventListener('online', online);
    void run();
    return () => {
      cancelled = true;
      clearTimeout(timer);
      window.removeEventListener('online', online);
    };
    // `key` captures the request's content; the object itself is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, engine, now]);
  return request === null ? null : state;
}

/** 'Trying again in 10 s.' or 'Trying again when the phone is back online.' */
export function retryText(state: ReestimateState, now: Epoch): string | null {
  if (state.problem === null || state.retryAt === null) {
    return null;
  }
  if (state.problem.kind === 'offline') {
    return t('live.retryOnline');
  }
  return t('live.retryIn', { s: Math.max(1, Math.ceil(state.retryAt - now)) });
}
