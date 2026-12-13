/**
 * Polls POST /api/live every 15 s while live mode is open.
 *
 * - Same-origin, relative URL: the app and the API share one origin. The browser sends the
 *   session cookie; the request declares `Content-Type: application/json`, as the server
 *   requires of every POST.
 * - The journey (train numbers + date) goes in the POST body, never in the URL, so it does
 *   not end up in proxy logs (CLAUDE.md rule 9).
 * - 401 stops polling and reports that the session ended (`onSignedOut`); 403 stops polling.
 *   429 backs off for Retry-After.
 * - Responses are validated against the LiveResponse contract before use.
 */
import type { LiveRequest, LiveResponse } from '@sprinter/contracts';
import { LIVE_POLL_INTERVAL_MS, parseLiveResponse } from '../domain/live.ts';

export const LIVE_ENDPOINT = '/api/live';
const REQUEST_TIMEOUT_MS = 10_000;
const MAX_BACKOFF_MS = 5 * 60_000;

export type LivePollError =
  'signed-out' | 'refused' | 'rate-limited' | 'offline' | 'server' | 'bad-response';

export interface LivePollState {
  readonly response: LiveResponse | null;
  /** Phone time (ms) of the last good response. */
  readonly receivedAt: number | null;
  readonly error: LivePollError | null;
}

export const POLL_ERROR_TEXT: Readonly<Record<LivePollError, string>> = {
  'signed-out': 'You are signed out: sign in again to get live data.',
  refused: 'The server refused live data for this session.',
  'rate-limited': 'The server asked us to slow down; retrying later.',
  offline: 'No connection to your Sprinter server.',
  server: 'The server had a problem; retrying.',
  'bad-response': 'The server sent something unexpected; retrying.',
};

export interface LivePollerOptions {
  readonly request: LiveRequest;
  readonly onUpdate: (state: LivePollState) => void;
  /** The server answered 401: the session ended. */
  readonly onSignedOut?: () => void;
  readonly fetchFn?: typeof fetch;
  readonly intervalMs?: number;
}

/** Start polling; returns a function that stops it. */
export function startLivePolling(options: LivePollerOptions): () => void {
  const fetchFn = options.fetchFn ?? ((input, init) => fetch(input, init));
  const intervalMs = options.intervalMs ?? LIVE_POLL_INTERVAL_MS;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let state: LivePollState = { response: null, receivedAt: null, error: null };
  const emit = (patch: Partial<LivePollState>): void => {
    state = { ...state, ...patch };
    if (!stopped) {
      options.onUpdate(state);
    }
  };
  const poll = async (): Promise<void> => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    let next = intervalMs;
    let keepGoing = true;
    try {
      const res = await fetchFn(LIVE_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(options.request),
        cache: 'no-store',
        credentials: 'same-origin',
        referrerPolicy: 'no-referrer',
        signal: controller.signal,
      });
      if (res.status === 401) {
        keepGoing = false;
        emit({ error: 'signed-out' });
        if (!stopped) {
          options.onSignedOut?.();
        }
      } else if (res.status === 403) {
        keepGoing = false;
        emit({ error: 'refused' });
      } else if (res.status === 429) {
        const retryS = Number(res.headers.get('Retry-After'));
        next = Math.min(
          MAX_BACKOFF_MS,
          Math.max(intervalMs, Number.isFinite(retryS) ? retryS * 1000 : 0),
        );
        emit({ error: 'rate-limited' });
      } else if (!res.ok) {
        emit({ error: 'server' });
      } else {
        let parsed: LiveResponse | null = null;
        try {
          parsed = parseLiveResponse(await res.json());
        } catch {
          parsed = null;
        }
        if (parsed === null) {
          emit({ error: 'bad-response' });
        } else {
          emit({ response: parsed, receivedAt: Date.now(), error: null });
        }
      }
    } catch {
      emit({ error: 'offline' });
    } finally {
      clearTimeout(timeout);
    }
    if (keepGoing && !stopped) {
      timer = setTimeout(() => void poll(), next);
    }
  };
  void poll();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
