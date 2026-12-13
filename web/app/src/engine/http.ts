/**
 * Requests to the Sprinter server, and their failures as messages for people.
 *
 * - Same origin, relative URLs (`/api/...`): the app and the API share one origin.
 * - The session is the server's `__Host-sprinter` cookie (HttpOnly). The browser sends it with
 *   every same-origin request; the app never reads or writes it.
 * - Every `POST`, `PUT`, `PATCH` and `DELETE` declares `Content-Type: application/json`, with or
 *   without a body: the server refuses a state-changing request without it (415).
 * - Only the two claim requests carry an `Authorization: Bearer` header, with the device token
 *   (`RequestOptions.bearer`).
 * - While an account is signed in, every request that needs a session names it in
 *   `X-Sprinter-Account` (its random id, `HttpDeps.account`). The public auth requests (auth
 *   state, sign-up, sign-in, recovery, the claim) name none (`RequestOptions.named: false`):
 *   the auth state is how the app learns who the session belongs to. The session cookie is shared by every tab of the browser; when
 *   another tab signed in with another account, the server answers 409 `account-changed`, and
 *   the app switches to the account the cookie now belongs to.
 * - Redirects are refused (`redirect: 'error'`): the API never redirects.
 * - Journeys travel in POST bodies, never in URLs (CLAUDE.md rule 9).
 * - Answers are never cached: `cache: 'no-store'` here, `Cache-Control: no-store` from the
 *   server, and the service worker leaves `/api` alone.
 * - Every failure is an `ApiFailure` whose message can be shown as it is. Server-written error
 *   details are generic texts (they never echo what was sent) and React escapes them.
 */
import { ACCOUNT_LIMITS, OUTCOME_LIMITS, type ApiError } from '@sprinter/contracts';

export type ErrorCode = NonNullable<ApiError['code']>;

export type FailureKind =
  /** The phone has no network. */
  | 'offline'
  /** The server could not be reached, or a proxy in front of it got no answer (502, 504). */
  | 'no-connection'
  | 'timeout'
  /** 401 `signed-out`: no valid session (never signed in, ended, or the account is gone). */
  | 'signed-out'
  /** 403 `step-up-required`: the request needs a fresh passkey check first. */
  | 'step-up-required'
  /** 409 `account-changed`: the session cookie belongs to another account than this tab's
   * (another tab signed in or out). */
  | 'account-changed'
  /** A passkey check was done for a request that needs a new tap to go on (a new passkey). */
  | 'tap-again'
  /** 401 or 403 for another reason: a passkey or recovery code not accepted, a disabled
   * account, admins only, sign-up closed, a recovery session. */
  | 'refused'
  /** 403 `cross-origin`: the app is open at an origin the server does not expect. */
  | 'forbidden'
  /** 429 `too-many-attempts`: the server locks this client out for a while. */
  | 'locked-out'
  /** 429 from a rate limit (requests or sign-ups). */
  | 'rate-limited'
  /** 503: no timetable yet, warming up, busy, data failed to load, or not configured. */
  | 'unavailable'
  /** 503 `calibration-pending`: what was learned is still being worked out; ask later. */
  | 'calibration-pending'
  /** 507 `storage-full`: the server's storage cap is reached; outcomes cannot be stored. */
  | 'storage-full'
  /** 409: the timetable changed since the search a re-estimate belongs to. */
  | 'snapshot-changed'
  /** 404 for an id the server does not have (an outcome, passkey, session, account, link). */
  | 'not-found'
  /** 409: the outcome log holds its maximum number of records. */
  | 'log-full'
  /** 409 for another reason: a username taken, the last admin or passkey, the passkey limit,
   * already claimed. */
  | 'conflict'
  /** 400 or 422: the server refused the request's content. */
  | 'invalid'
  | 'too-large'
  /** The browser's passkey dialog failed, was cancelled or is not supported (`passkey.ts`). */
  | 'passkey'
  /** 415, 500, another status, or a route the server does not have. */
  | 'server'
  /** An answer the app cannot read. */
  | 'bad-response';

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

export const OFFLINE_TEXT = 'Offline: Sprinter needs a connection to your server.';
export const NO_CONNECTION_TEXT = 'No connection to your Sprinter server.';
export const SIGNED_OUT_TEXT = 'You are signed out. Sign in again.';
export const ACCOUNT_CHANGED_TEXT =
  'Another tab or window changed the account this browser is signed in with. Sprinter switches ' +
  'to it.';
/** The header that names the account this tab expects the session to belong to. */
export const ACCOUNT_HEADER = 'X-Sprinter-Account';

export const DEFAULT_TIMEOUT_MS = 15_000;
/** Search and re-estimate: the server may wait up to 20 s for its engine to warm up. */
export const PLANNING_TIMEOUT_MS = 40_000;
/** Import: up to 26 MiB up, then 20,000 records stored. */
export const IMPORT_TIMEOUT_MS = 120_000;

export type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

const UNSAFE: ReadonlySet<Method> = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export interface RequestOptions {
  /** A value sent as JSON. */
  readonly json?: unknown;
  /** Text sent as it is, as JSON (an import file). */
  readonly text?: string;
  readonly timeoutMs?: number;
  /** The device token, sent as a bearer token: the claim of the first admin account only. */
  readonly bearer?: string;
  /** false: a public auth request, which names no account (default true). */
  readonly named?: boolean;
}

export interface Http {
  /** The parsed JSON answer (null for 204). Throws `ApiFailure`. */
  call(method: Method, path: string, options?: RequestOptions): Promise<unknown>;
}

export interface HttpDeps {
  readonly fetch?: typeof fetch;
  /** The id of the account this tab is signed in with; null when signed out. */
  readonly account?: () => string | null;
  /** False when the phone knows it has no network (`navigator.onLine`). */
  readonly online?: () => boolean;
}

function retryAfterS(header: string | null): number | null {
  if (header === null || !/^\d{1,6}$/.test(header.trim())) {
    return null;
  }
  return Number(header.trim());
}

export function retryText(s: number | null): string {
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
  busy: 'Your Sprinter server is busy. Try again in a moment.',
};

export const CALIBRATION_PENDING_TEXT =
  'Your Sprinter server is still working out what it learned from your outcomes.';

/** What an error code means, in plain words (codes not listed fall back to the status). */
const CODE_TEXT: Partial<Record<ErrorCode, string>> = {
  'signed-out': SIGNED_OUT_TEXT,
  'step-up-required': 'Confirm with your passkey first.',
  'recovery-only': 'This recovery session can only add a new passkey.',
  forbidden: 'Only an admin can do this.',
  'passkey-failed': 'This passkey was not accepted.',
  'challenge-expired': 'The passkey request expired. Tap the button to start again.',
  'claim-refused': 'Your Sprinter server refused this device token.',
  'passkey-limit': `An account holds at most ${ACCOUNT_LIMITS.maxPasskeys} passkeys: remove one first.`,
  'account-disabled': 'This account is disabled. Ask the admin of this Sprinter server.',
  'recovery-failed':
    'Recovery refused: the username and code do not match, or the link is used or expired.',
  'sign-up-closed': 'Sign-up is closed on this Sprinter server.',
  'sign-up-unavailable': 'Sign-up opens once this Sprinter server has its admin account.',
  'invite-invalid': 'Sign-up needs a valid invite link from the admin.',
  'username-invalid': 'This username is not available. Choose another.',
  'username-taken': 'This username is taken. Choose another.',
  'claim-unavailable': 'This Sprinter server already has its admin account.',
  'last-admin': 'The server must keep at least one enabled admin.',
  'last-passkey': 'This is your only passkey: add another one before removing it.',
  'confirmation-mismatch': 'Type your username exactly as it is to confirm.',
  'cross-origin':
    'Your Sprinter server refused this request: the app is open at an address the server ' +
    'does not expect (SPRINTER_PUBLIC_ORIGIN).',
};

export async function failureOf(res: Response): Promise<ApiFailure> {
  const body = await errorBody(res);
  const code = body?.code ?? null;
  const detail = body?.detail ?? null;
  const retry = retryAfterS(res.headers.get('Retry-After'));
  const known = code === null ? undefined : CODE_TEXT[code];
  const fail = (kind: FailureKind, message: string): ApiFailure =>
    new ApiFailure(kind, message, res.status, code, retry);
  switch (res.status) {
    case 400:
      return code === 'passkey-failed'
        ? fail('refused', known ?? 'This passkey was not accepted.')
        : fail(
            'invalid',
            known ?? `Your Sprinter server refused the request: ${detail ?? 'invalid'}.`,
          );
    case 401:
      return code === 'signed-out' || code === null
        ? fail('signed-out', SIGNED_OUT_TEXT)
        : fail('refused', known ?? 'Your Sprinter server refused this.');
    case 507:
      return fail(
        'storage-full',
        "Your Sprinter server's storage is full: nothing more can be stored. Tell its admin.",
      );
    case 403:
      if (code === 'cross-origin') {
        return fail('forbidden', CODE_TEXT['cross-origin'] ?? '');
      }
      if (code === 'step-up-required') {
        return fail('step-up-required', known ?? '');
      }
      return fail('refused', known ?? 'Your Sprinter server refused this request.');
    case 404:
      return code === 'not-found'
        ? fail('not-found', 'This is no longer on your Sprinter server.')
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
      if (code === 'forbidden') {
        return fail('conflict', 'Delete your own account on the Account screen.');
      }
      if (code === 'account-changed') {
        return fail('account-changed', ACCOUNT_CHANGED_TEXT);
      }
      return fail(
        'conflict',
        known ?? `Your Sprinter server refused this: ${detail ?? 'conflict'}.`,
      );
    case 413:
      return fail('too-large', 'Too large for your Sprinter server.');
    case 415:
      return fail(
        'server',
        'Your Sprinter server refused the format of this request (HTTP 415). Reload the app.',
      );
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
      if (known !== undefined) {
        return fail('invalid', known);
      }
      const fields = body?.fields ?? [];
      const where = fields.length === 0 ? '' : ` (${fields.join(', ')})`;
      return fail(
        'invalid',
        `Your Sprinter server refused the request: ${detail ?? 'invalid'}${where}.`,
      );
    }
    case 429:
      if (code === 'rate-limited') {
        return fail('rate-limited', `Too many requests: try again ${retryText(retry)}.`);
      }
      if (code === 'sign-up-limit') {
        return fail('rate-limited', `Too many sign-ups right now: try again ${retryText(retry)}.`);
      }
      return fail('locked-out', `Too many failed attempts: try again ${retryText(retry)}.`);
    case 503: {
      if (code === 'calibration-pending') {
        return fail('calibration-pending', CALIBRATION_PENDING_TEXT);
      }
      const unavailable = code === null ? undefined : UNAVAILABLE[code];
      if (unavailable !== undefined) {
        return fail('unavailable', unavailable);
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

export function createHttp(deps: HttpDeps = {}): Http {
  const fetchFn = deps.fetch ?? ((input, init) => fetch(input, init));
  const online =
    deps.online ?? (() => typeof navigator === 'undefined' || navigator.onLine !== false);
  return {
    async call(method, path, options = {}) {
      const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        return await send(method, path, options, controller, timeoutMs);
      } finally {
        clearTimeout(timer);
      }
    },
  };

  async function send(
    method: Method,
    path: string,
    options: RequestOptions,
    controller: AbortController,
    timeoutMs: number,
  ): Promise<unknown> {
    const timedOut = (): ApiFailure =>
      new ApiFailure(
        'timeout',
        `${NO_CONNECTION_TEXT} It did not answer within ${Math.round(timeoutMs / 1000)} s.`,
      );
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (UNSAFE.has(method)) {
      headers['Content-Type'] = 'application/json';
    }
    if (options.bearer !== undefined) {
      headers['Authorization'] = `Bearer ${options.bearer}`;
    }
    const account = options.named === false ? null : (deps.account?.() ?? null);
    if (account !== null) {
      headers[ACCOUNT_HEADER] = account;
    }
    let body: string | undefined;
    if (options.text !== undefined) {
      body = options.text;
    } else if (options.json !== undefined) {
      body = JSON.stringify(options.json);
    }
    let res: Response;
    try {
      res = await fetchFn(path, {
        method,
        headers,
        ...(body === undefined ? {} : { body }),
        cache: 'no-store',
        credentials: 'same-origin',
        redirect: 'error',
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
