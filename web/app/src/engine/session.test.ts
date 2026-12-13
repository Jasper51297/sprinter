// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';
import { ApiFailure } from './http.ts';
import { watchSignedOut, withStepUp } from './session.ts';

const signedOut = new ApiFailure('signed-out', 'You are signed out.', 401, 'signed-out');
const stepUpNeeded = new ApiFailure('step-up-required', 'Confirm.', 403, 'step-up-required');

describe('watchSignedOut', () => {
  it('tells the app when a call finds the session ended, and still fails the call', async () => {
    const onSignedOut = vi.fn();
    const api = watchSignedOut(
      {
        ok: async (n: number) => n * 2,
        ended: async () => Promise.reject(signedOut),
        other: async () => Promise.reject(new ApiFailure('server', 'Oops.')),
        counter: 3,
      },
      onSignedOut,
    );
    expect(await api.ok(4)).toBe(8);
    await expect(api.other()).rejects.toMatchObject({ kind: 'server' });
    expect(onSignedOut).not.toHaveBeenCalled();
    await expect(api.ended()).rejects.toBe(signedOut);
    expect(onSignedOut).toHaveBeenCalledTimes(1);
    expect(api.counter).toBe(3);
  });
});

describe('withStepUp', () => {
  it('runs the step-up when the server asks for one, then tries the call once more', async () => {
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
    const api = withStepUp({ call }, stepUp);
    expect(await api.call()).toBe('done');
    expect(stepUp).toHaveBeenCalledTimes(1);
    expect(call).toHaveBeenCalledTimes(2);
  });

  it('tries once more only: a second refusal reaches the caller', async () => {
    const call = vi.fn(async () => Promise.reject(stepUpNeeded));
    const stepUp = vi.fn(async () => undefined);
    await expect(withStepUp({ call }, stepUp).call()).rejects.toBe(stepUpNeeded);
    expect(call).toHaveBeenCalledTimes(2);
    expect(stepUp).toHaveBeenCalledTimes(1);
  });

  it('a cancelled step-up fails the call without trying again', async () => {
    const call = vi.fn(async () => Promise.reject(stepUpNeeded));
    const cancelled = new ApiFailure('refused', 'Not done.');
    const api = withStepUp({ call }, () => Promise.reject(cancelled));
    await expect(api.call()).rejects.toBe(cancelled);
    expect(call).toHaveBeenCalledTimes(1);
  });

  it('other failures pass through untouched, without a step-up', async () => {
    const stepUp = vi.fn(async () => undefined);
    const api = withStepUp({ call: async () => Promise.reject(signedOut) }, stepUp);
    await expect(api.call()).rejects.toBe(signedOut);
    expect(stepUp).not.toHaveBeenCalled();
  });
});
