/**
 * Whether this browser is signed in, as the server says (`GET /api/auth/state`), and the
 * step-up prompt.
 *
 * - At start the app asks the server. Until it answers, nothing else is shown. When it cannot
 *   be reached (offline, no connection), the app opens its normal screens, which say so, and
 *   asks again when the phone comes back online.
 * - Sign-in, recovery and step-up answer with a new `AuthState`; sign-up and the claim with one
 *   plus the 8 recovery codes, which the app shows once (`codes`) before anything else.
 * - Any request that fails with `signed-out` (`engine/session.ts`) ends the signed-in screens:
 *   the app asks the server again and shows the sign-in screen with a note. One that fails with
 *   `account-changed` makes the app ask again too.
 * - Tabs: the session cookie is shared by every tab of the browser. After this tab signs in or
 *   out, claims, recovers or deletes the account, it tells the other tabs (`AuthChannel`, a
 *   `BroadcastChannel` named `sprinter-auth`; the message carries no data), and they ask the
 *   server again. Every tab also asks again whenever it becomes visible.
 * - Step-up: a request that needs a fresh passkey check asks for one in a dialog that names the
 *   action (a tap starts the browser's passkey dialog, which some browsers allow only right
 *   after a tap). Actions are message keys (`auth.action.*`), written in the active language
 *   when the dialog is drawn (`stepUpActionText`). Requests that need it at the same time share
 *   one dialog. Waiting requests are dropped after `STEP_UP_WAIT_MS`, and when the signed-in
 *   screens close.
 */
import type { AccountView, AuthState, SignUpResult } from '@sprinter/contracts';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiFailure, failureText, type FailureKind } from './engine/http.ts';
import { t, type Key } from './i18n/index.ts';

export type AuthStatus =
  | { readonly kind: 'checking' }
  /** The server could not be asked. */
  | { readonly kind: 'unreachable'; readonly error: string; readonly errorKind: FailureKind | null }
  | { readonly kind: 'signed-out'; readonly state: AuthState }
  /** A recovery-only session: the one thing it can do is register a new passkey. */
  | { readonly kind: 'recovery'; readonly state: AuthState }
  | { readonly kind: 'signed-in'; readonly state: AuthState; readonly account: AccountView };

/** Tells the other tabs of this browser that the signed-in account may have changed. */
export interface AuthChannel {
  announce(): void;
  listen(onChange: () => void): () => void;
}

export const NO_CHANNEL: AuthChannel = {
  announce: () => undefined,
  listen: () => () => undefined,
};

/** The channel between tabs; none where the browser has no `BroadcastChannel`. */
export function broadcastAuthChannel(name = 'sprinter-auth'): AuthChannel {
  if (typeof BroadcastChannel !== 'function') {
    return NO_CHANNEL;
  }
  const channel = new BroadcastChannel(name);
  return {
    announce: () => channel.postMessage('auth-changed'),
    listen(onChange) {
      const handler = (): void => onChange();
      channel.addEventListener('message', handler);
      return () => channel.removeEventListener('message', handler);
    },
  };
}

/**
 * A note for the sign-in screen: a text, or a function that writes it in the active language
 * when it is drawn (`noticeText`).
 */
export type Notice = string | (() => string);

/** The notice as text, in the active language. */
export function noticeText(notice: Notice): string {
  return typeof notice === 'function' ? notice() : notice;
}

export interface Auth {
  readonly status: AuthStatus;
  /** Recovery codes to show once, until `codesSaved()`; null when there are none. */
  readonly codes: readonly string[] | null;
  /** A note for the sign-in screen ("You were signed out."); null for none. */
  readonly notice: Notice | null;
  /** Ask the server again; `notice` is shown on the sign-in screen. */
  refresh(notice?: Notice): Promise<void>;
  /** Use the server's answer to sign-in, recovery or step-up. */
  accept(state: AuthState): void;
  /** Use the answer to sign-up or the claim: signed in, with recovery codes to show once. */
  acceptNew(result: SignUpResult): void;
  codesSaved(): void;
  /** A request found the session ended (or it was ended here): back to the sign-in screen. */
  signedOut(notice?: Notice): void;
  /** The session now belongs to another account (a new full session after recovery, or
   * another tab's change): ask the server again and tell the other tabs. */
  changed(): Promise<void>;
}

function statusOf(state: AuthState): AuthStatus {
  if (state.account === null) {
    return { kind: 'signed-out', state };
  }
  if (state.recoveryOnly) {
    return { kind: 'recovery', state };
  }
  return { kind: 'signed-in', state, account: state.account };
}

/** Who the status says is signed in, as a key ('' for nobody). */
function whoOf(status: AuthStatus): string {
  return status.kind === 'signed-in' || status.kind === 'recovery'
    ? `${status.kind}:${status.state.account?.id ?? ''}`
    : '';
}

/** The default note after the session ended by itself. */
export const signedOutNotice = (): string => t('auth.signedOutNotice');

export function useAuth(ask: () => Promise<AuthState>, channel: AuthChannel = NO_CHANNEL): Auth {
  const [status, setStatus] = useState<AuthStatus>({ kind: 'checking' });
  const [codes, setCodes] = useState<readonly string[] | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  /** Counts questions and answers, so an older answer never overwrites a newer one. */
  const generation = useRef(0);
  const current = useRef<AuthStatus>(status);
  useEffect(() => {
    current.current = status;
  }, [status]);

  const accept = useCallback(
    (state: AuthState) => {
      generation.current += 1;
      const next = statusOf(state);
      const changedAccount = whoOf(next) !== whoOf(current.current);
      setStatus(next);
      if (state.account !== null) {
        setNotice(null);
      }
      if (changedAccount) {
        channel.announce();
      }
    },
    [channel],
  );

  /** Ask the server; only the newest question's answer counts. */
  const askServer = useCallback((): Promise<void> => {
    const mine = ++generation.current;
    return ask().then(
      (state) => {
        if (mine === generation.current) {
          setStatus(statusOf(state));
        }
      },
      (e: unknown) => {
        if (mine === generation.current) {
          setStatus({
            kind: 'unreachable',
            error: failureText(e),
            errorKind: e instanceof ApiFailure ? e.kind : null,
          });
        }
      },
    );
  }, [ask]);

  const refresh = useCallback(
    (text?: Notice): Promise<void> => {
      if (text !== undefined) {
        setNotice(() => text);
      }
      return askServer();
    },
    [askServer],
  );

  useEffect(() => {
    void askServer();
  }, [askServer]);

  // Another tab changed the account, or this tab comes back into view: ask again.
  useEffect(() => {
    const again = (): void => void askServer();
    const onVisible = (): void => {
      if (document.visibilityState === 'visible') {
        again();
      }
    };
    const stop = channel.listen(again);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [channel, askServer]);

  // Unreachable: ask again when the phone is back online.
  const unreachable = status.kind === 'unreachable';
  useEffect(() => {
    if (!unreachable || typeof window === 'undefined') {
      return undefined;
    }
    const retry = (): void => void askServer();
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [unreachable, askServer]);

  const acceptNew = useCallback(
    (result: SignUpResult) => {
      setCodes(result.recoveryCodes);
      accept(result.state);
    },
    [accept],
  );

  const signedOut = useCallback(
    (text: Notice = signedOutNotice) => {
      setNotice(() => text);
      setCodes(null);
      setStatus((s) =>
        s.kind === 'signed-in' || s.kind === 'recovery' || s.kind === 'unreachable'
          ? { kind: 'checking' }
          : s,
      );
      channel.announce();
      void refresh();
    },
    [refresh, channel],
  );

  const changed = useCallback(async () => {
    channel.announce();
    await refresh();
  }, [refresh, channel]);

  return {
    status,
    codes,
    notice,
    refresh,
    accept,
    acceptNew,
    codesSaved: useCallback(() => setCodes(null), []),
    signedOut,
    changed,
  };
}

// ---- step-up ----------------------------------------------------------------------------------

/** How long a request waits for the passkey check before it is dropped. */
export const STEP_UP_WAIT_MS = 3 * 60_000;

export const stepUpCancelledText = (): string => t('auth.stepUp.cancelled');
export const stepUpExpiredText = (): string => t('auth.stepUp.expired');
export const stepUpClosedText = (): string => t('auth.stepUp.closed');

/** What each account and admin request is for, as the step-up dialog names it (message keys). */
export const ACCOUNT_ACTIONS = {
  addPasskey: 'auth.action.addPasskey',
  removePasskey: 'auth.action.removePasskey',
  newRecoveryCodes: 'auth.action.newRecoveryCodes',
  deleteAccount: 'auth.action.deleteOwnAccount',
} as const satisfies Readonly<Record<string, Key>>;
export const ADMIN_ACTIONS = {
  accounts: 'auth.action.accounts',
  setDisabled: 'auth.action.setDisabled',
  setRole: 'auth.action.setRole',
  deleteAccount: 'auth.action.deleteAccount',
  recoveryLink: 'auth.action.recoveryLink',
  invite: 'auth.action.invite',
  links: 'auth.action.links',
  revokeLink: 'auth.action.revokeLink',
  signUpSettings: 'auth.action.signUpSettings',
  setSignUpSettings: 'auth.action.setSignUpSettings',
  audit: 'auth.action.audit',
} as const satisfies Readonly<Record<string, Key>>;

type ActionKey =
  | (typeof ACCOUNT_ACTIONS)[keyof typeof ACCOUNT_ACTIONS]
  | (typeof ADMIN_ACTIONS)[keyof typeof ADMIN_ACTIONS]
  | 'auth.action.goOn';

const ACTION_KEYS: ReadonlySet<string> = new Set<ActionKey>([
  ...Object.values(ACCOUNT_ACTIONS),
  ...Object.values(ADMIN_ACTIONS),
  'auth.action.goOn',
]);

const isActionKey = (action: string): action is ActionKey => ACTION_KEYS.has(action);

/** A waiting action in the active language ("add a passkey"); any other text as it is. */
export function stepUpActionText(action: string): string {
  return isActionKey(action) ? t(action) : action;
}

/** The step-up the dialog shows: the actions waiting for it (message keys, or texts). */
export interface StepUpRequest {
  readonly actions: readonly string[];
}

/**
 * The step-up as a promise for `withStepUp`, and what the dialog shows. A second step-up while
 * one waits joins it (its action is added). The waiting requests fail after `waitMs`, and when
 * the component using this unmounts.
 */
export function useStepUpPrompt(waitMs: number = STEP_UP_WAIT_MS): {
  readonly request: StepUpRequest | null;
  readonly stepUp: (action: string) => Promise<void>;
  readonly done: () => void;
  readonly cancel: () => void;
} {
  const [request, setRequest] = useState<StepUpRequest | null>(null);
  const waiting = useRef<{
    promise: Promise<void>;
    resolve: () => void;
    reject: (reason: ApiFailure) => void;
    actions: string[];
    timer: ReturnType<typeof setTimeout>;
  } | null>(null);

  const settle = useCallback((failure: ApiFailure | null) => {
    const w = waiting.current;
    if (w === null) {
      return;
    }
    waiting.current = null;
    clearTimeout(w.timer);
    if (failure === null) {
      w.resolve();
    } else {
      w.reject(failure);
    }
  }, []);

  const stepUp = useCallback(
    (action: string): Promise<void> => {
      const w = waiting.current;
      if (w !== null) {
        if (!w.actions.includes(action)) {
          w.actions.push(action);
          setRequest({ actions: [...w.actions] });
        }
        return w.promise;
      }
      let resolve!: () => void;
      let reject!: (reason: ApiFailure) => void;
      const promise = new Promise<void>((res, rej) => {
        resolve = res;
        reject = rej;
      });
      const timer = setTimeout(() => {
        settle(new ApiFailure('refused', stepUpExpiredText));
        setRequest(null);
      }, waitMs);
      waiting.current = { promise, resolve, reject, actions: [action], timer };
      setRequest({ actions: [action] });
      return promise;
    },
    [settle, waitMs],
  );

  // The signed-in screens close (signed out, another account): nothing waits any more.
  useEffect(() => () => settle(new ApiFailure('refused', stepUpClosedText)), [settle]);

  const done = useCallback(() => {
    settle(null);
    setRequest(null);
  }, [settle]);

  const cancel = useCallback(() => {
    settle(new ApiFailure('refused', stepUpCancelledText));
    setRequest(null);
  }, [settle]);

  return { request, stepUp, done, cancel };
}
