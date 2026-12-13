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
 *   after a tap). Requests that need it at the same time share one dialog. Waiting requests are
 *   dropped after `STEP_UP_WAIT_MS`, and when the signed-in screens close.
 */
import type { AccountView, AuthState, SignUpResult } from '@sprinter/contracts';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiFailure, failureText, type FailureKind } from './engine/http.ts';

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

export interface Auth {
  readonly status: AuthStatus;
  /** Recovery codes to show once, until `codesSaved()`; null when there are none. */
  readonly codes: readonly string[] | null;
  /** A note for the sign-in screen ("You were signed out."); null for none. */
  readonly notice: string | null;
  /** Ask the server again; `notice` is shown on the sign-in screen. */
  refresh(notice?: string): Promise<void>;
  /** Use the server's answer to sign-in, recovery or step-up. */
  accept(state: AuthState): void;
  /** Use the answer to sign-up or the claim: signed in, with recovery codes to show once. */
  acceptNew(result: SignUpResult): void;
  codesSaved(): void;
  /** A request found the session ended (or it was ended here): back to the sign-in screen. */
  signedOut(notice?: string): void;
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

export const SIGNED_OUT_NOTICE = 'You were signed out. Sign in again.';

export function useAuth(ask: () => Promise<AuthState>, channel: AuthChannel = NO_CHANNEL): Auth {
  const [status, setStatus] = useState<AuthStatus>({ kind: 'checking' });
  const [codes, setCodes] = useState<readonly string[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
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
    (text?: string): Promise<void> => {
      if (text !== undefined) {
        setNotice(text);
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
    (text: string = SIGNED_OUT_NOTICE) => {
      setNotice(text);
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

export const STEP_UP_CANCELLED_TEXT = 'It needs a check with your passkey first.';
export const STEP_UP_EXPIRED_TEXT = 'The passkey check was not confirmed in time. Try again.';
export const STEP_UP_CLOSED_TEXT = 'The passkey check was closed.';

/** What each account and admin request is for, as the step-up dialog names it. */
export const ACCOUNT_ACTIONS: Readonly<Record<string, string>> = {
  addPasskey: 'add a passkey',
  removePasskey: 'remove a passkey',
  newRecoveryCodes: 'make new recovery codes',
  deleteAccount: 'delete your account',
};
export const ADMIN_ACTIONS: Readonly<Record<string, string>> = {
  accounts: 'show the accounts',
  setDisabled: 'disable or enable an account',
  setRole: 'change who is an admin',
  deleteAccount: 'delete an account',
  recoveryLink: 'create a recovery link',
  invite: 'create an invite link',
  links: 'show the links',
  revokeLink: 'revoke a link',
  signUpSettings: 'show the sign-up settings',
  setSignUpSettings: 'change the sign-up settings',
  audit: 'show the audit log',
};

/** The step-up the dialog shows: the actions waiting for it. */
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
        settle(new ApiFailure('refused', STEP_UP_EXPIRED_TEXT));
        setRequest(null);
      }, waitMs);
      waiting.current = { promise, resolve, reject, actions: [action], timer };
      setRequest({ actions: [action] });
      return promise;
    },
    [settle, waitMs],
  );

  // The signed-in screens close (signed out, another account): nothing waits any more.
  useEffect(() => () => settle(new ApiFailure('refused', STEP_UP_CLOSED_TEXT)), [settle]);

  const done = useCallback(() => {
    settle(null);
    setRequest(null);
  }, [settle]);

  const cancel = useCallback(() => {
    settle(new ApiFailure('refused', STEP_UP_CANCELLED_TEXT));
    setRequest(null);
  }, [settle]);

  return { request, stepUp, done, cancel };
}
