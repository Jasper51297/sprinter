/**
 * What every server call shares about the session, added around the server interfaces
 * (`AppEngine`, `OutcomeLog`, `AccountApi`, `AdminApi`) without changing them:
 *
 * - `watchSession`: a call that fails with `signed-out` (the session ended, was revoked, or the
 *   account was disabled or deleted) or with `account-changed` (another tab changed the account
 *   the browser is signed in with) tells the app, which asks the server who is signed in. The
 *   failure still reaches the caller.
 * - `withStepUp`: a call that fails with `step-up-required` runs the step-up (the app asks for
 *   a passkey check, naming the action: `actions` maps a method's name to the message key of
 *   its action, `auth.action.*`) and is then tried once more. A call listed in
 *   `needsTap` is not tried again: making a new passkey needs a fresh tap, so it fails with
 *   `tap-again` and the person taps once more. When the person cancels the step-up, or it is
 *   not confirmed in time, its failure reaches the caller instead.
 *
 * Both return a new object with the same methods; other properties are copied as they are.
 */
import { t } from '../i18n/index.ts';
import { ApiFailure } from './http.ts';

type AnyMethod = (...args: never[]) => unknown;
type Wrapped = (...args: unknown[]) => Promise<unknown>;

function wrapMethods<T extends object>(
  target: T,
  wrap: (method: Wrapped, name: string) => Wrapped,
): T {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(target)) {
    if (typeof value === 'function') {
      const method = value as AnyMethod;
      result[key] = wrap(async (...args: unknown[]) => method.apply(target, args as never[]), key);
    } else {
      result[key] = value;
    }
  }
  return result as T;
}

export interface SessionEvents {
  /** A request found the session ended. */
  readonly signedOut: () => void;
  /** A request found the session belongs to another account than this tab's. */
  readonly accountChanged: () => void;
}

export function watchSession<T extends object>(target: T, events: SessionEvents): T {
  return wrapMethods(target, (method) => async (...args) => {
    try {
      return await method(...args);
    } catch (e) {
      if (e instanceof ApiFailure && e.kind === 'signed-out') {
        events.signedOut();
      } else if (e instanceof ApiFailure && e.kind === 'account-changed') {
        events.accountChanged();
      }
      throw e;
    }
  });
}

export const tapAgainText = (): string => t('auth.tapAgain');

export function withStepUp<T extends object>(
  target: T,
  stepUp: (action: string) => Promise<void>,
  actions: Readonly<Record<string, string>>,
  needsTap: ReadonlySet<string> = new Set(),
): T {
  return wrapMethods(target, (method, name) => async (...args) => {
    try {
      return await method(...args);
    } catch (e) {
      if (!(e instanceof ApiFailure) || e.kind !== 'step-up-required') {
        throw e;
      }
    }
    await stepUp(actions[name] ?? 'auth.action.goOn');
    if (needsTap.has(name)) {
      throw new ApiFailure('tap-again', tapAgainText);
    }
    return method(...args);
  });
}
