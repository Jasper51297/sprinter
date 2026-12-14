/**
 * What the server learned from your outcomes (`GET /api/calibration`), for History and Settings.
 *
 * When the server is still working it out, it answers 503 `calibration-pending`. The view then
 * says so (`pending`) and asks again after the server's `Retry-After` (at least 2 s), doubling
 * the wait each time up to 30 s, and gives up after `MAX_TRIES` answers with that message
 * (until the screen asks again: `key` changes). This stays far inside the server's read limit.
 */
import type { CalibrationView } from '@sprinter/contracts';
import { useEffect, useState } from 'react';
import type { OutcomeLog } from './engine/api.ts';
import { ApiFailure, calibrationPendingText, failureText } from './engine/http.ts';
import { t } from './i18n/index.ts';

export const FIRST_WAIT_MS = 2_000;
export const MAX_WAIT_MS = 30_000;
export const MAX_TRIES = 6;

export interface CalibrationState {
  readonly view: CalibrationView | null;
  readonly error: string | null;
  /** The server is still working it out; the view asks again by itself. */
  readonly pending: boolean;
  /** Show another view at once (a setting changed; the server's next answer replaces it). */
  readonly setView: (update: (view: CalibrationView | null) => CalibrationView | null) => void;
}

/** The wait before asking again after the `attempt`-th pending answer. */
export function pendingWaitMs(failure: ApiFailure, attempt: number): number {
  const hinted = (failure.retryAfterS ?? 0) * 1000;
  return Math.min(MAX_WAIT_MS, Math.max(hinted, FIRST_WAIT_MS * 2 ** attempt));
}

/** Why the view could not be loaded: a failure, or the server still working it out after
 * `MAX_TRIES` answers. Kept as it is and written in words when drawn. */
type Problem = { readonly kind: 'failed'; readonly error: unknown } | { readonly kind: 'gave-up' };

function problemText(problem: Problem): string {
  return problem.kind === 'gave-up'
    ? t('history.pending.lookAgain', { pending: calibrationPendingText() })
    : failureText(problem.error);
}

export function useCalibrationView(outcomes: OutcomeLog, key: unknown): CalibrationState {
  const [view, setView] = useState<CalibrationView | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = (attempt: number): void => {
      outcomes.calibration().then(
        (v) => {
          if (!cancelled) {
            setView(v);
            setProblem(null);
            setPending(false);
          }
        },
        (err: unknown) => {
          if (cancelled) {
            return;
          }
          if (err instanceof ApiFailure && err.kind === 'calibration-pending') {
            if (attempt + 1 < MAX_TRIES) {
              setPending(true);
              timer = setTimeout(() => ask(attempt + 1), pendingWaitMs(err, attempt));
              return;
            }
            setPending(false);
            setProblem({ kind: 'gave-up' });
            return;
          }
          setPending(false);
          setProblem({ kind: 'failed', error: err });
        },
      );
    };
    ask(0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [outcomes, key]);

  // Written now, in the language active while drawing.
  const error = problem === null ? null : problemText(problem);
  return { view, error, pending, setView };
}
