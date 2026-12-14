// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';
import { ApiFailure } from './http.ts';
import { TAP_AGAIN_TEXT, watchSession, withStepUp } from './session.ts';

const signedOut = new ApiFailure('signed-out', 'You are signed out.', 401, 'signed-out');
const stepUpNeeded = new ApiFailure('step-up-required', 'Confirm.', 403, 'step-up-required');
const otherAccount = new ApiFailure('account-changed', 'Another tab.', 409);

describe('watchSession', () => {
  it('tells the app when a call finds the session ended or another account, and still fails it', async () => {
    const events = { signedOut: vi.fn(), accountChanged: vi.fn() };
    const api = watchSession(
      {
        ok: async (n: number) => n * 2,
        ended: async () => Promise.reject(signedOut),
        switched: async () => Promise.reject(otherAccount),
        other: async () => Promise.reject(new ApiFailure('server', 'Oops.')),
        counter: 3,
      },
      events,
    );
    expect(await api.ok(4)).toBe(8);
    await expect(api.other()).rejects.toMatchObject({ kind: 'server' });
    expect(events.signedOut).not.toHaveBeenCalled();
    await expect(api.ended()).rejects.toBe(signedOut);
    expect(events.signedOut).toHaveBeenCalledTimes(1);
    await expect(api.switched()).rejects.toBe(otherAccount);
    expect(events.accountChanged).toHaveBeenCalledTimes(1);
    expect(api.counter).toBe(3);
  });
});

describe('withStepUp', () => {
  const ACTIONS = { call: 'do the thing' };

  it('runs the step-up for the named action, then tries the call once more', async () => {
    let steppedUp = false;
    const call = vi.fn(async () => {
      if (!steppedUp) {
        throw stepUpNeeded;
      }
      return 'done';
    });
    const stepUp = vi.fn(async () => {
      steppedUp = true;
    });
    const api = withStepUp({ call }, stepUp, ACTIONS);
    expect(await api.call()).toBe('done');
    expect(stepUp).toHaveBeenCalledWith('do the thing');
    expect(call).toHaveBeenCalledTimes(2);
  });

  it('a call that needs a fresh tap is not tried again after the step-up', async () => {
    const call = vi.fn(async () => Promise.reject(stepUpNeeded));
    const stepUp = vi.fn(async () => undefined);
    const api = withStepUp({ call }, stepUp, ACTIONS, new Set(['call']));
    await expect(api.call()).rejects.toMatchObject({ kind: 'tap-again', message: TAP_AGAIN_TEXT });
    expect(call).toHaveBeenCalledTimes(1);
    expect(stepUp).toHaveBeenCalledTimes(1);
  });

  it('tries once more only: a second refusal reaches the caller', async () => {
    const call = vi.fn(async () => Promise.reject(stepUpNeeded));
    const stepUp = vi.fn(async () => undefined);
    await expect(withStepUp({ call }, stepUp, ACTIONS).call()).rejects.toBe(stepUpNeeded);
    expect(call).toHaveBeenCalledTimes(2);
    expect(stepUp).toHaveBeenCalledTimes(1);
  });

  it('a cancelled step-up fails the call without trying again', async () => {
    const call = vi.fn(async () => Promise.reject(stepUpNeeded));
    const cancelled = new ApiFailure('refused', 'Not done.');
    const api = withStepUp({ call }, () => Promise.reject(cancelled), ACTIONS);
    await expect(api.call()).rejects.toBe(cancelled);
    expect(call).toHaveBeenCalledTimes(1);
  });

  it('other failures pass through untouched, without a step-up', async () => {
    const stepUp = vi.fn(async () => undefined);
    const api = withStepUp({ call: async () => Promise.reject(signedOut) }, stepUp, ACTIONS);
    await expect(api.call()).rejects.toBe(signedOut);
    expect(stepUp).not.toHaveBeenCalled();
  });
});
