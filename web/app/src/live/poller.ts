/**
 * Polls POST /api/live every 15 s while live mode is open.
 *
 * - Same-origin, relative URL: the app and the API share one origin (decision D4).
 * - The journey (train numbers + date) goes in the POST body, never in the URL, so it does
 *   not end up in proxy logs (CLAUDE.md rule 9).
 * - The device token is sent as a bearer token. It was typed in once in Settings and lives only
 *   on this phone; it is never logged or shown.
 * - 401/403 stops polling (the token is wrong). 429 backs off for Retry-After.
 * - Responses are validated against the LiveResponse contract before use.
 */
import type { LiveRequest, LiveResponse } from '@sprinter/contracts';
import { LIVE_POLL_INTERVAL_MS, parseLiveResponse } from '../domain/live.ts';

export const LIVE_ENDPOINT = '/api/live';
const REQUEST_TIMEOUT_MS = 10_000;
const MAX_BACKOFF_MS = 5 * 60_000;

export type LivePollError =
  'no-token' | 'unauthorized' | 'rate-limited' | 'offline' | 'server' | 'bad-response';

export interface LivePollState {
  readonly response: LiveResponse | null;
  /** Phone time (ms) of the last good response. */
  readonly receivedAt: number | null;
  readonly error: LivePollError | null;
}

export const POLL_ERROR_TEXT: Readonly<Record<LivePollError, string>> = {
  'no-token': 'No device token: add it in Settings to get live data.',
  unauthorized: 'The server rejected the device token. Check it in Settings.',
  'rate-limited': 'The server asked us to slow down; retrying later.',
  offline: 'No connection to your Sprinter server.',
  server: 'The server had a problem; retrying.',
  'bad-response': 'The server sent something unexpected; retrying.',
};

export interface LivePollerOptions {
  readonly request: LiveRequest;
  readonly token: string | null;
  readonly onUpdate: (state: LivePollState) => void;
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
  const token = options.token;
  if (token === null || token === '') {
    emit({ error: 'no-token' });
    return () => {
      stopped = true;
    };
  }

  const poll = async (): Promise<void> => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    let next = intervalMs;
    let keepGoing = true;
    try {
      const res = await fetchFn(LIVE_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(options.request),
        cache: 'no-store',
        credentials: 'same-origin',
        referrerPolicy: 'no-referrer',
        signal: controller.signal,
      });
      if (res.status === 401 || res.status === 403) {
        keepGoing = false;
        emit({ error: 'unauthorized' });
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
