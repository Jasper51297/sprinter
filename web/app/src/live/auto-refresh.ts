/**
 * The results refresh themselves: while the screen is visible and an option it shows still
 * departs ahead, the search's question is asked again every 60 s (the same stations, time and
 * profile, with the server's current live data). The selected option stays selected
 * (`domain/identity.ts`). It stops while the page is hidden and asks at once when it is shown
 * again after 60 s or more; it stops for good once every option it shows has left.
 *
 * A failure is shown and the next attempt by itself waits 60 s, or the server's `Retry-After`
 * when that is longer (a busy server's 2 s never makes it ask sooner, and each attempt asks every
 * page still ahead again). Refresh asks at once. A refusal (signed out, another account) ends the
 * screen. After a refresh refused for its rate (429), nothing is asked by itself while `stopped`
 * holds: the app keeps that until a refresh works again (Refresh) or a new search is made.
 */
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { Epoch } from '../engine/api.ts';
import { ApiFailure } from '../engine/http.ts';

export const REFRESH_EVERY_S = 60;

/** Failures after which nothing is asked again by itself. */
const FINAL = new Set(['signed-out', 'account-changed', 'refused', 'forbidden', 'locked-out']);

function subscribeVisibility(onChange: () => void): () => void {
  document.addEventListener('visibilitychange', onChange);
  return () => document.removeEventListener('visibilitychange', onChange);
}

const visible = (): boolean => document.visibilityState !== 'hidden';

export interface AutoRefresh {
  /** A refresh (by itself or asked for) is under way. */
  readonly refreshing: boolean;
  /** Why the latest refresh failed (the error itself); null when it worked. */
  readonly failure: unknown;
  /** Whether it refreshes by itself now. */
  readonly running: boolean;
  /** It does not refresh by itself after a rate limit (until Refresh works). */
  readonly stopped: boolean;
  /** Ask again now (the Refresh button). */
  refreshNow(): Promise<void>;
}

export function useAutoRefresh(options: {
  /** Ask the question again. Throws `ApiFailure`. */
  readonly refresh: () => Promise<void>;
  readonly now: () => Epoch;
  /** When the shown answer arrived (phone time); null without one. */
  readonly answeredAt: Epoch | null;
  /** False once every option shown has left. */
  readonly ahead: boolean;
  /** A refresh was refused for its rate: nothing is asked by itself. */
  readonly stopped: boolean;
}): AutoRefresh {
  const { refresh, now, answeredAt, ahead, stopped } = options;
  const shown = useSyncExternalStore(subscribeVisibility, visible, () => true);
  const [refreshing, setRefreshing] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  /** Phone time before which no attempt is made by itself (after a failure). */
  const [notBefore, setNotBefore] = useState<Epoch | null>(null);
  const busy = useRef(false);

  const refreshNow = useCallback(async () => {
    if (busy.current) {
      return;
    }
    busy.current = true;
    setRefreshing(true);
    try {
      await refresh();
      setFailure(null);
      setNotBefore(null);
    } catch (e) {
      setFailure(e);
      const asked = e instanceof ApiFailure && e.retryAfterS !== null ? e.retryAfterS : 0;
      setNotBefore(now() + Math.max(REFRESH_EVERY_S, asked));
    } finally {
      busy.current = false;
      setRefreshing(false);
    }
  }, [refresh, now]);

  const final = failure instanceof ApiFailure && FINAL.has(failure.kind);
  const running = shown && ahead && answeredAt !== null && !final && !stopped;

  useEffect(() => {
    if (!running || answeredAt === null) {
      return undefined;
    }
    const due = Math.max(answeredAt + REFRESH_EVERY_S, notBefore ?? 0);
    const timer = setTimeout(() => void refreshNow(), Math.max(0, (due - now()) * 1000));
    return () => clearTimeout(timer);
  }, [running, answeredAt, notBefore, now, refreshNow]);

  return { refreshing, failure, running, stopped, refreshNow };
}

/** Re-renders the component every `periodMs` (for countdowns and ages). */
export function useTicker(periodMs: number): void {
  const [, setTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), periodMs);
    return () => clearInterval(id);
  }, [periodMs]);
}
