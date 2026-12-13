/**
 * What every server call shares about the session, added around the server interfaces
 * (`AppEngine`, `OutcomeLog`, `AccountApi`, `AdminApi`) without changing them:
 *
 * - `watchSignedOut`: a call that fails with `signed-out` (the session ended, was revoked, or
 *   the account was disabled or deleted) tells the app, which shows the sign-in screen. The
 *   failure still reaches the caller.
 * - `withStepUp`: a call that fails with `step-up-required` runs the step-up (the app asks
 *   for a passkey check) and is then tried once more. When the person cancels the step-up, its
 *   failure reaches the caller instead.
 *
 * Both return a new object with the same methods; other properties are copied as they are.
 */
import { ApiFailure } from './http.ts';

type AnyMethod = (...args: never[]) => unknown;

function wrapMethods<T extends object>(
  target: T,
  wrap: (
    method: (...args: unknown[]) => Promise<unknown>,
  ) => (...args: unknown[]) => Promise<unknown>,
): T {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(target)) {
    if (typeof value === 'function') {
      const method = value as AnyMethod;
      result[key] = wrap(async (...args: unknown[]) => method.apply(target, args as never[]));
    } else {
      result[key] = value;
    }
  }
  return result as T;
}

export function watchSignedOut<T extends object>(target: T, onSignedOut: () => void): T {
  return wrapMethods(target, (method) => async (...args) => {
    try {
      return await method(...args);
    } catch (e) {
      if (e instanceof ApiFailure && e.kind === 'signed-out') {
        onSignedOut();
      }
      throw e;
    }
  });
}

export function withStepUp<T extends object>(target: T, stepUp: () => Promise<void>): T {
  return wrapMethods(target, (method) => async (...args) => {
    try {
      return await method(...args);
    } catch (e) {
      if (!(e instanceof ApiFailure) || e.kind !== 'step-up-required') {
        throw e;
      }
    }
    await stepUp();
    return method(...args);
  });
}
