/**
 * Requests to the Sprinter server, and their failures as messages for people.
 *
 * - Same origin, relative URLs (`/api/...`): the app and the API share one origin (decision D4).
 * - Every request carries the device token as a bearer token. `token()` is read for each request,
 *   so a token saved in Settings is used by the very next one. The request's timeout starts
 *   before that read, so a phone storage that does not answer ends the request with a message.
 * - Journeys travel in POST bodies, never in URLs (CLAUDE.md rule 9).
 * - Answers are never cached: `cache: 'no-store'` here, `Cache-Control: no-store` from the
 *   server, and the service worker leaves `/api` alone.
 * - Every failure is an `ApiFailure` whose message can be shown as it is. Server-written error
 *   details are generic texts (they never echo what was sent) and React escapes them.
 */
import { OUTCOME_LIMITS, type ApiError } from '@sprinter/contracts';

export type ErrorCode = NonNullable<ApiError['code']>;

export type FailureKind =
  /** No device token on this phone: nothing was sent. */
  | 'no-token'
  /** The phone has no network. */
  | 'offline'
  /** The server could not be reached, or a proxy in front of it got no answer (502, 504). */
  | 'no-connection'
  | 'timeout'
  /** 401: the server refused the device token. */
  | 'refused'
  /** 403: the request came from an origin the server does not expect. */
  | 'forbidden'
  /** 429 after refused device tokens: the server locks this client out for a while. */
  | 'locked-out'
  /** 429 from the search rate limit. */
  | 'rate-limited'
  /** 503: no timetable yet, warming up, busy, data failed to load, or not configured. */
  | 'unavailable'
  /** 409: the timetable changed since the search a re-estimate belongs to. */
  | 'snapshot-changed'
  /** 404 for an outcome id the server does not have. */
  | 'not-found'
  /** 409: the outcome log holds its maximum number of records. */
  | 'log-full'
  /** 422: the server refused the request's content. */
  | 'invalid'
  | 'too-large'
  /** 500, another status, or a route the server does not have. */
  | 'server'
  /** An answer the app cannot read. */
  | 'bad-response'
  /** The phone's storage did not give the device token in time, or failed. Nothing was sent. */
  | 'storage';

export class ApiFailure extends Error {
  readonly kind: FailureKind;
  readonly status: number | null;
  readonly code: ErrorCode | null;
  readonly retryAfterS: number | null;

  constructor(
    kind: FailureKind,
    message: string,
    status: number | null = null,
    code: ErrorCode | null = null,
    retryAfterS: number | null = null,
  ) {
    super(message);
    this.name = 'ApiFailure';
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.retryAfterS = retryAfterS;
  }
}

/** The message to show for anything a server call threw. */
export function failureText(error: unknown): string {
  return error instanceof ApiFailure
    ? error.message
    : 'Something went wrong in the app. Try again.';
}

export const NO_TOKEN_TEXT = 'No device token: enter it in Settings.';
export const OFFLINE_TEXT = 'Offline: Sprinter needs a connection to your server.';
export const NO_CONNECTION_TEXT = 'No connection to your Sprinter server.';
export const STORAGE_TEXT =
  "Sprinter could not read the device token from this phone's storage. Close other Sprinter " +
  'tabs or windows and try again.';

export const DEFAULT_TIMEOUT_MS = 15_000;
/** Search and re-estimate: the server may wait up to 20 s for its engine to warm up. */
export const PLANNING_TIMEOUT_MS = 40_000;
/** Import: up to 26 MiB up, then 20,000 records stored. */
export const IMPORT_TIMEOUT_MS = 120_000;

export type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export interface RequestOptions {
  /** A value sent as JSON. */
  readonly json?: unknown;
  /** Text sent as it is, as JSON (an import file). */
  readonly text?: string;
  readonly timeoutMs?: number;
}

export interface Http {
  /** The parsed JSON answer (null for 204). Throws `ApiFailure`. */
  call(method: Method, path: string, options?: RequestOptions): Promise<unknown>;
}

export interface HttpDeps {
  /** The device token saved on this phone, read for every request. */
  readonly token: () => Promise<string | null>;
  readonly fetch?: typeof fetch;
  /** False when the phone knows it has no network (`navigator.onLine`). */
  readonly online?: () => boolean;
}

function retryAfterS(header: string | null): number | null {
  if (header === null || !/^\d{1,6}$/.test(header.trim())) {
    return null;
  }
  return Number(header.trim());
}

function retryText(s: number | null): string {
  if (s === null) {
    return 'later';
  }
  return s < 120 ? `in ${s} s` : `in ${Math.ceil(s / 60)} min`;
}

/** The `ApiError` body of an error answer; null when there is none (a proxy's HTML page). */
async function errorBody(res: Response): Promise<ApiError | null> {
  try {
    const v: unknown = await res.json();
    if (typeof v !== 'object' || v === null || typeof (v as ApiError).detail !== 'string') {
      return null;
    }
    const e = v as ApiError;
    return {
      detail: e.detail.slice(0, 200),
      code: typeof e.code === 'string' ? e.code : null,
      fields: Array.isArray(e.fields)
        ? e.fields.filter((f): f is string => typeof f === 'string').slice(0, 5)
        : null,
    };
  } catch {
    return null;
  }
}

const UNAVAILABLE: Partial<Record<ErrorCode, string>> = {
  'no-data':
    'Your Sprinter server has no timetable yet. Its worker builds one when it first starts; ' +
    'try again in a few minutes.',
  'warming-up': 'Your Sprinter server is starting its routing engine. Try again in a few seconds.',
  busy: 'Your Sprinter server is busy with other searches. Try again in a moment.',
};

export async function failureOf(res: Response): Promise<ApiFailure> {
  const body = await errorBody(res);
  const code = body?.code ?? null;
  const detail = body?.detail ?? null;
  const retry = retryAfterS(res.headers.get('Retry-After'));
  const fail = (kind: FailureKind, message: string): ApiFailure =>
    new ApiFailure(kind, message, res.status, code, retry);
  switch (res.status) {
    case 401:
      return fail('refused', 'Device token refused: check it in Settings.');
    case 403:
      return fail(
        'forbidden',
        'Your Sprinter server refused this request: the app is open at an address the server ' +
          'does not expect (SPRINTER_PUBLIC_ORIGIN).',
      );
    case 404:
      return code === 'not-found'
        ? fail('not-found', 'This outcome is no longer on your Sprinter server.')
        : fail(
            'server',
            'Your Sprinter server does not offer this request. Is it older than the app?',
          );
    case 409:
      if (code === 'snapshot-changed') {
        return fail(
          'snapshot-changed',
          'The timetable on your server was updated after this search. Search again.',
        );
      }
      if (code === 'outcome-log-full') {
        return fail(
          'log-full',
          `The outcome log on your server is full (${OUTCOME_LIMITS.maxRecords.toLocaleString('en-GB')} records).`,
        );
      }
      break;
    case 413:
      return fail('too-large', 'Too large for your Sprinter server.');
    case 422: {
      if (code === 'unknown-station') {
        return fail(
          'invalid',
          'That station is not in the timetable on your server. Choose the stations again.',
        );
      }
      if (code === 'invalid-profile') {
        return fail('invalid', `Your Sprinter server refused the profile: ${detail ?? 'invalid'}.`);
      }
      const fields = body?.fields ?? [];
      const where = fields.length === 0 ? '' : ` (${fields.join(', ')})`;
      return fail(
        'invalid',
        `Your Sprinter server refused the request: ${detail ?? 'invalid'}${where}.`,
      );
    }
    case 429:
      return code === 'rate-limited'
        ? fail('rate-limited', `Too many searches: try again ${retryText(retry)}.`)
        : fail('locked-out', `Too many refused device tokens: try again ${retryText(retry)}.`);
    case 503: {
      const known = code === null ? undefined : UNAVAILABLE[code];
      if (known !== undefined) {
        return fail('unavailable', known);
      }
      if (detail !== null) {
        return fail('unavailable', `Your Sprinter server cannot answer: ${detail}.`);
      }
      break;
    }
  }
  if (body === null && (res.status === 502 || res.status === 503 || res.status === 504)) {
    // Not the API's own JSON: the proxy in front of it (Nginx Proxy Manager) got no answer.
    return fail('no-connection', `${NO_CONNECTION_TEXT} The proxy in front of it got no answer.`);
  }
  return fail('server', `Your Sprinter server had a problem (HTTP ${res.status}).`);
}

export function createHttp(deps: HttpDeps): Http {
  const fetchFn = deps.fetch ?? ((input, init) => fetch(input, init));
  const online =
    deps.online ?? (() => typeof navigator === 'undefined' || navigator.onLine !== false);
  return {
    async call(method, path, options = {}) {
      const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const token = await tokenWithin(deps.token, controller.signal);
        return await send(method, path, options, token, controller, timeoutMs);
      } finally {
        clearTimeout(timer);
      }
    },
  };

  async function send(
    method: Method,
    path: string,
    options: RequestOptions,
    token: string,
    controller: AbortController,
    timeoutMs: number,
  ): Promise<unknown> {
    const timedOut = (): ApiFailure =>
      new ApiFailure(
        'timeout',
        `${NO_CONNECTION_TEXT} It did not answer within ${Math.round(timeoutMs / 1000)} s.`,
      );
    const headers: Record<string, string> = {
      Accept: 'application/json',
      Authorization: `Bearer ${token}`,
    };
    let body: string | undefined;
    if (options.text !== undefined) {
      body = options.text;
    } else if (options.json !== undefined) {
      body = JSON.stringify(options.json);
    }
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    let res: Response;
    try {
      res = await fetchFn(path, {
        method,
        headers,
        ...(body === undefined ? {} : { body }),
        cache: 'no-store',
        credentials: 'same-origin',
        referrerPolicy: 'no-referrer',
        signal: controller.signal,
      });
    } catch {
      if (controller.signal.aborted) {
        throw timedOut();
      }
      throw online()
        ? new ApiFailure('no-connection', NO_CONNECTION_TEXT)
        : new ApiFailure('offline', OFFLINE_TEXT);
    }
    if (!res.ok) {
      throw await failureOf(res);
    }
    if (res.status === 204) {
      return null;
    }
    try {
      return (await res.json()) as unknown;
    } catch {
      throw controller.signal.aborted
        ? timedOut()
        : new ApiFailure(
            'bad-response',
            'Your Sprinter server sent an answer the app cannot read.',
            res.status,
          );
    }
  }
}

/** The saved token, or a failure when storage fails or has not answered when `signal` aborts. */
async function tokenWithin(
  read: () => Promise<string | null>,
  signal: AbortSignal,
): Promise<string> {
  const token = await new Promise<string | null>((resolve, reject) => {
    const stalled = (): void => reject(new ApiFailure('storage', STORAGE_TEXT));
    signal.addEventListener('abort', stalled, { once: true });
    read().then(
      (value) => {
        signal.removeEventListener('abort', stalled);
        resolve(value);
      },
      () => {
        signal.removeEventListener('abort', stalled);
        reject(new ApiFailure('storage', STORAGE_TEXT));
      },
    );
  });
  if (token === null || token === '') {
    throw new ApiFailure('no-token', NO_TOKEN_TEXT);
  }
  return token;
}
