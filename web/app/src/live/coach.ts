/**
 * Coach advice (`POST /api/coach`, decision D30): which coach to ride in at each change of an
 * itinerary, and the itinerary estimated again from the trains' positions.
 *
 * - The answer is kept per itinerary (the object of the search it came from), so the itinerary,
 *   its changes and live mode share one answer; a new search asks again. The request carries
 *   that search's snapshot id, profile, deadline, moment and modes (an option added by
 *   "Earlier" or "Later" uses its own answer's; decision M20).
 * - `useCoach` asks once when the itinerary is first shown; live mode passes `everyMs` to ask
 *   again at most that often.
 * - A 503 (no NS key on the server, or busy) hides the advice without a word. A 429 keeps what
 *   is shown and tries once more after the server's `Retry-After`. Any other failure tries once
 *   more after `RETRY_MS`, then hides the advice. Nothing is ever shown about a failure: without
 *   advice the screens look as they do without it.
 */
import type {
  CoachAdvice,
  CoachRequest,
  CoachView,
  Itinerary,
  SearchView,
} from '@sprinter/contracts';
import { useEffect, useState } from 'react';
import type { AppEngine, Epoch } from '../engine/api.ts';
import { ApiFailure } from '../engine/http.ts';
import { chosenModes } from '../domain/pages.ts';

export const RETRY_MS = 5_000;
/** The longest `Retry-After` followed. */
const MAX_HINTED_MS = 5 * 60_000;

interface Entry {
  readonly view: CoachView | null;
  readonly hidden: boolean;
  /** When it was asked for last (the screen's clock). */
  readonly at: Epoch;
}

const ENTRIES = new WeakMap<Itinerary, Entry>();

/**
 * The request for `it`, one itinerary of `search`; null when the search has no window. The
 * server measures the age of live data against the search's own moment (`result.askedAt`).
 */
export function coachRequestFor(search: SearchView, it: Itinerary): CoachRequest | null {
  if (search.result.window === null) {
    return null;
  }
  return {
    snapshotId: search.snapshotId,
    profileId: search.query.profile.id,
    itinerary: it,
    deadline: search.deadline,
    askedAt: search.result.askedAt,
    // A fallback the server searches again keeps to the search's modes (decision D34).
    modes: chosenModes(search.query.modes),
  };
}

/**
 * The coach advice for `it` (null while there is none), asked for as described above. `now` is
 * the screen's clock (epoch seconds); with `everyMs` the advice is asked for again that often.
 */
export function useCoach(
  engine: AppEngine,
  search: SearchView | null,
  it: Itinerary | null,
  now: () => Epoch,
  everyMs?: number,
): CoachView | null {
  const [, redraw] = useState(0);
  useEffect(() => {
    if (search === null || it === null) {
      return undefined;
    }
    const request = coachRequestFor(search, it);
    if (request === null) {
      return undefined;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const keep = (entry: Entry): void => {
      ENTRIES.set(it, entry);
      if (!cancelled) {
        redraw((n) => n + 1);
      }
    };
    const ask = async (retried: boolean): Promise<void> => {
      const before = ENTRIES.get(it);
      try {
        keep({ view: await engine.coach(request), hidden: false, at: now() });
      } catch (e) {
        const failure = e instanceof ApiFailure ? e : null;
        const last = { view: before?.view ?? null, hidden: false, at: now() };
        if (failure?.kind === 'rate-limited') {
          keep(last);
          if (!retried && !cancelled) {
            const wait = Math.min(MAX_HINTED_MS, (failure.retryAfterS ?? 5) * 1000);
            timer = setTimeout(() => void ask(true), wait);
          }
        } else if (failure?.status !== 503 && !retried && !cancelled) {
          keep(last);
          timer = setTimeout(() => void ask(true), RETRY_MS);
        } else {
          keep({ view: null, hidden: true, at: now() });
        }
      }
    };
    const entry = ENTRIES.get(it);
    const due =
      entry === undefined ||
      (everyMs !== undefined && !entry.hidden && (now() - entry.at) * 1000 >= everyMs);
    if (due) {
      void ask(false);
    }
    const interval =
      everyMs === undefined
        ? undefined
        : setInterval(() => {
            if (ENTRIES.get(it)?.hidden !== true) {
              void ask(false);
            }
          }, everyMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      clearInterval(interval);
    };
  }, [engine, search, it, now, everyMs]);
  const entry = it === null ? undefined : ENTRIES.get(it);
  return entry === undefined || entry.hidden ? null : entry.view;
}

/** What to show for `it`: the coach's itinerary when the trains' positions changed it. */
export function shownItinerary(it: Itinerary, coach: CoachView | null): Itinerary {
  return coach !== null && coach.updated && coach.itinerary.legs.length === it.legs.length
    ? coach.itinerary
    : it;
}

/** The advice for the change at `legIndex`; null when there is none. */
export function adviceFor(coach: CoachView | null, legIndex: number): CoachAdvice | null {
  return coach?.changes.find((c) => c.leg === legIndex)?.advice ?? null;
}
