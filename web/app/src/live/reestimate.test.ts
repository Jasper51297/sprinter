// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { ApiFailure, type FailureKind } from '../engine/http.ts';
import { retryDelayMs, retryText } from './reestimate.ts';

const failure = (kind: FailureKind, retryAfterS: number | null = null) =>
  new ApiFailure(kind, 'message', null, null, retryAfterS);

describe('retryDelayMs: when a failed re-estimate is tried again', () => {
  it('backs off from 5 s to at most 60 s for failures that may pass', () => {
    for (const kind of ['offline', 'no-connection', 'timeout', 'server', 'bad-response'] as const) {
      expect([0, 1, 2, 3, 4, 5].map((n) => retryDelayMs(failure(kind), n))).toEqual([
        5_000, 10_000, 20_000, 40_000, 60_000, 60_000,
      ]);
    }
  });

  it('waits for the Retry-After the server asks for (429, 503)', () => {
    expect(retryDelayMs(failure('rate-limited', 12), 0)).toBe(12_000);
    expect(retryDelayMs(failure('unavailable', 5), 3)).toBe(5_000);
    expect(retryDelayMs(failure('unavailable', 99_999), 0)).toBe(300_000);
    expect(retryDelayMs(failure('unavailable'), 0)).toBe(5_000);
  });

  it('never retries a refusal, a lockout, a changed timetable or a refused request', () => {
    for (const kind of [
      'signed-out',
      'step-up-required',
      'refused',
      'forbidden',
      'locked-out',
      'snapshot-changed',
      'invalid',
    ] as const) {
      expect(retryDelayMs(failure(kind, 30), 0)).toBeNull();
    }
  });

  it('says when it tries again', () => {
    const state = { code: '12', neededS: null, movementS: null, retryAt: 1010 };
    expect(retryText({ ...state, problem: failure('timeout') }, 1000)).toBe(
      'Trying again in 10 s.',
    );
    expect(retryText({ ...state, problem: failure('offline') }, 1000)).toBe(
      'Trying again when the phone is back online.',
    );
    expect(retryText({ ...state, retryAt: null, problem: failure('refused') }, 1000)).toBeNull();
  });
});
