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
 *   the app asks the server again and shows the sign-in screen with a note.
 * - Step-up: a request that needs a fresh passkey check asks for one in a dialog (a tap starts
 *   the browser's passkey dialog, which some browsers allow only right after a tap). Requests
 *   that need it at the same time share one dialog.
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

export interface Auth {
  readonly status: AuthStatus;
  /** Recovery codes to show once, until `codesSaved()`; null when there are none. */
  readonly codes: readonly string[] | null;
  /** A note for the sign-in screen ("You were signed out."); null for none. */
  readonly notice: string | null;
  /** Ask the server again. */
  refresh(): Promise<void>;
  /** Use the server's answer to sign-in, recovery or step-up. */
  accept(state: AuthState): void;
  /** Use the answer to sign-up or the claim: signed in, with recovery codes to show once. */
  acceptNew(result: SignUpResult): void;
  codesSaved(): void;
  /** A request found the session ended (or it was ended here): back to the sign-in screen. */
  signedOut(notice?: string): void;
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

export const SIGNED_OUT_NOTICE = 'You were signed out. Sign in again.';

export function useAuth(ask: () => Promise<AuthState>): Auth {
  const [status, setStatus] = useState<AuthStatus>({ kind: 'checking' });
  const [codes, setCodes] = useState<readonly string[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  /** Counts questions and answers, so an older answer never overwrites a newer one. */
  const generation = useRef(0);

  const accept = useCallback((state: AuthState) => {
    generation.current += 1;
    setStatus(statusOf(state));
    if (state.account !== null) {
      setNotice(null);
    }
  }, []);

  /** Ask the server; only the newest question's answer counts. */
  const refresh = useCallback((): Promise<void> => {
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

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Unreachable: ask again when the phone is back online.
  const unreachable = status.kind === 'unreachable';
  useEffect(() => {
    if (!unreachable || typeof window === 'undefined') {
      return undefined;
    }
    const retry = (): void => void refresh();
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [unreachable, refresh]);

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
      void refresh();
    },
    [refresh],
  );

  return {
    status,
    codes,
    notice,
    refresh,
    accept,
    acceptNew,
    codesSaved: useCallback(() => setCodes(null), []),
    signedOut,
  };
}

/** A step-up waiting for the person: the dialog resolves or rejects it. */
export interface StepUpRequest {
  resolve(): void;
  reject(reason: ApiFailure): void;
}

export const STEP_UP_CANCELLED_TEXT = 'It needs a check with your passkey first.';

/**
 * The step-up as a promise for `withStepUp`, and the request the dialog shows. A second
 * step-up while one waits gets the same promise.
 */
export function useStepUpPrompt(): {
  readonly request: StepUpRequest | null;
  readonly stepUp: () => Promise<void>;
  readonly done: () => void;
  readonly cancel: () => void;
} {
  const [request, setRequest] = useState<StepUpRequest | null>(null);
  const waiting = useRef<Promise<void> | null>(null);
  const current = useRef<StepUpRequest | null>(null);

  const stepUp = useCallback((): Promise<void> => {
    if (waiting.current !== null) {
      return waiting.current;
    }
    const promise = new Promise<void>((resolve, reject) => {
      const req: StepUpRequest = { resolve, reject };
      current.current = req;
      setRequest(req);
    });
    waiting.current = promise;
    const clear = (): void => {
      waiting.current = null;
      current.current = null;
    };
    promise.then(clear, clear);
    return promise;
  }, []);

  const done = useCallback(() => {
    current.current?.resolve();
    setRequest(null);
  }, []);

  const cancel = useCallback(() => {
    current.current?.reject(new ApiFailure('refused', STEP_UP_CANCELLED_TEXT));
    setRequest(null);
  }, []);

  return { request, stepUp, done, cancel };
}
