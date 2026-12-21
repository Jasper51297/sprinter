/**
 * The results as pages (decision M20). The first page is the answer to the question asked; each
 * press of "Earlier" or "Later" adds one more answer, a search of its own. The lists the screens
 * show are all pages' options merged: the bets and the official options each in departure order
 * (then arrival, then fewer changes, as the server orders one answer; decision M17), without
 * repeating an itinerary already listed. Each option keeps the answer it came from, so its
 * details, re-estimates, live mode and coach advice use that answer's snapshot id and lookup.
 *
 * - "Later" searches the hour after the last departure considered: the latest departure of an
 *   option shown, or the end of a leaving-after answer's window when that is later (its
 *   departures were all searched already).
 * - "Earlier" searches the hour before the first departure considered (the earliest option
 *   shown, or the start of a leaving-after answer's window), never before the server's clock:
 *   the request names that departure with `earlierS` = 1 h and `windowS` = 0, and the server
 *   starts the window no earlier than its clock (decision M17). Once an answer's window was cut
 *   by the clock at or after the first departure considered, nothing earlier is left to find.
 * - An arrive-by question adds leave-after hours around its options in the same way; its own
 *   window is used only when it has no option.
 * - A search holds at most `MAX_PAGES` pages: the first answer and five presses.
 * - A refresh asks again only the pages that still hold an option leaving at or after now
 *   (`toRefresh`); the lists' freshness (`answeredAt`) is that of those pages.
 */
import type {
  DepartureWindow,
  Itinerary,
  Mode,
  SearchLookup,
  SearchRequest,
  SearchView,
} from '@sprinter/contracts';
import type { Epoch } from '../engine/api.ts';
import type { Group } from '../routes.ts';

/** One hour of departures: what one press of "Earlier" or "Later" searches. */
export const PAGE_S = 3600;

/**
 * The most pages one search holds: the first answer and five presses of "Earlier" or "Later".
 * Every page a refresh asks again is one search request, counted against the server's limit of
 * 30 a minute per account.
 */
export const MAX_PAGES = 6;

/** One answer of the server, and the phone time it arrived. */
export interface Page {
  readonly view: SearchView;
  readonly receivedAt: Epoch;
}

/** An option of the merged lists, with the answer it came from. */
export interface Option {
  readonly it: Itinerary;
  readonly view: SearchView;
}

/** The merged lists: Sprinter bets and official-style options. */
export interface Merged {
  readonly bets: readonly Option[];
  readonly official: readonly Option[];
}

export type Direction = 'earlier' | 'later';

function platformId(lookup: SearchLookup, idx: number): string {
  return lookup.platforms[idx]?.id ?? `?${idx}`;
}

/**
 * An itinerary's rides as one string: each ride's trip and its planned boarding and alighting
 * platforms (ids, not row indices, so answers from two timetable snapshots compare).
 */
export function ridesKey(it: Itinerary, lookup: SearchLookup): string {
  return it.legs
    .map((leg) =>
      leg.kind === 'ride'
        ? `${leg.tripId}:${platformId(lookup, leg.from.plannedIdx)}>${platformId(lookup, leg.to.plannedIdx)}`
        : '|',
    )
    .join('');
}

const byDeparture = (a: Option, b: Option): number =>
  a.it.departure - b.it.departure || a.it.arrival - b.it.arrival || a.it.transfers - b.it.transfers;

/**
 * The pages' lists merged in departure order. Each page's own order is kept (the server's; a
 * single page is shown exactly as it came), and of two options that compare equal the earlier
 * page's comes first.
 */
function interleave(lists: readonly (readonly Option[])[]): Option[] {
  const queues = lists.map((list) => [...list]);
  const out: Option[] = [];
  for (;;) {
    let best: Option[] | undefined;
    for (const queue of queues) {
      const head = queue[0];
      const current = best?.[0];
      if (head !== undefined && (current === undefined || byDeparture(head, current) < 0)) {
        best = queue;
      }
    }
    const taken = best?.shift();
    if (taken === undefined) {
      return out;
    }
    out.push(taken);
  }
}

/**
 * Every page's options, each list in departure order, each itinerary once: the first page
 * (in the order they were added) that holds it keeps it.
 */
export function mergePages(pages: readonly Page[]): Merged {
  const seen = new Set<string>();
  const take = (view: SearchView, list: readonly Itinerary[]): Option[] => {
    const out: Option[] = [];
    for (const it of list) {
      const key = ridesKey(it, view.lookup);
      if (!seen.has(key)) {
        seen.add(key);
        out.push({ it, view });
      }
    }
    return out;
  };
  const official = pages.map(({ view }) => take(view, view.result.baseline));
  const bets = pages.map(({ view }) => take(view, view.result.aggressive));
  return { bets: interleave(bets), official: interleave(official) };
}

/** The option a route points at; null when there is none. */
export function optionIn(merged: Merged, group: Group, index: number): Option | null {
  return (group === 'bet' ? merged.bets : merged.official)[index] ?? null;
}

/** `modes` as a request names them: at least one, or null for every mode. */
export function chosenModes(
  modes: readonly Mode[] | null | undefined,
): Exclude<SearchRequest['modes'], undefined> {
  const [head, ...tail] = modes ?? [];
  return head === undefined ? null : [head, ...tail];
}

/** What every page of one question shares: stations, changes, profile and modes (a search
 * saved by an earlier app version has no modes: every mode). */
function questionOf(view: SearchView) {
  const q = view.query;
  return {
    from: q.from,
    to: q.to,
    maxTransfers: q.maxTransfers,
    profileId: q.profile.id,
    modes: chosenModes(q.modes),
  };
}

/** The question `view` answered, to ask it again (same stations, time, window, profile and
 * modes). */
export function requestOf(view: SearchView): SearchRequest {
  const q = view.query;
  return q.arriveBy !== null
    ? { ...questionOf(view), arriveBy: q.arriveBy, windowS: q.windowS }
    : {
        ...questionOf(view),
        departAfter: q.departAfter ?? 0,
        earlierS: q.earlierS,
        windowS: q.windowS,
      };
}

function options(view: SearchView): readonly Itinerary[] {
  return [...view.result.baseline, ...view.result.aggressive];
}

/**
 * The departures the pages considered: from the first to the last departure of an option, and
 * every leaving-after window. An arrive-by answer's window counts only when no page has an
 * option (its departures are not all shown). Null without any.
 */
export function considered(pages: readonly Page[]): DepartureWindow | null {
  let start = Infinity;
  let end = -Infinity;
  for (const { view } of pages) {
    for (const it of options(view)) {
      start = Math.min(start, it.departure);
      end = Math.max(end, it.departure);
    }
    const w = view.result.window;
    if (view.timeMode === 'depart-after' && w !== null) {
      start = Math.min(start, w.start);
      end = Math.max(end, w.end);
    }
  }
  if (start === Infinity) {
    return pages[0]?.view.result.window ?? null;
  }
  return { start, end };
}

/**
 * True when the server's clock cut the start of `view`'s window: nothing leaving before
 * `window.start` could still be taken when it answered.
 */
export function cutByClock(view: SearchView): boolean {
  const w = view.result.window;
  if (w === null) {
    return false;
  }
  const q = view.query;
  return view.timeMode === 'arrive-by'
    ? w.start > w.end - q.windowS
    : w.start > (q.departAfter ?? w.start) - q.earlierS;
}

/** Whether "Earlier" can still find something: no page's window was cut by the clock at or
 * after the first departure considered (time only moves on). */
export function earlierPossible(pages: readonly Page[]): boolean {
  const span = considered(pages);
  if (span === null) {
    return false;
  }
  return !pages.some(
    ({ view }) => cutByClock(view) && (view.result.window?.start ?? 0) >= span.start,
  );
}

/**
 * The request for the next page: the first page's stations, profile, changes and modes, leaving
 * after a time; null when the pages give no departures to go from (an answer without a window).
 */
export function pageRequest(pages: readonly Page[], direction: Direction): SearchRequest | null {
  const first = pages[0];
  const span = considered(pages);
  if (first === undefined || span === null) {
    return null;
  }
  const question = questionOf(first.view);
  return direction === 'later'
    ? { ...question, departAfter: span.end, earlierS: 0, windowS: PAGE_S }
    : { ...question, departAfter: span.start, earlierS: PAGE_S, windowS: 0 };
}

/** Whether the search holds as many pages as it may (`MAX_PAGES`): no more can be added. */
export function pagesFull(pages: readonly Page[]): boolean {
  return pages.length >= MAX_PAGES;
}

/** `pages` with `page` added at the end; null when they already hold `MAX_PAGES` (checked
 * again once an answer is in: another page may have been added while it was on its way). */
export function withPage(pages: readonly Page[], page: Page): readonly Page[] | null {
  return pagesFull(pages) ? null : [...pages, page];
}

/**
 * The pages a refresh asks again: those holding an option that leaves at or after `now`, in
 * their order. When none does, only the first page, so that Refresh still asks the question.
 */
export function toRefresh(pages: readonly Page[], now: Epoch): readonly Page[] {
  const ahead = pages.filter(({ view }) => options(view).some((it) => it.departure >= now));
  if (ahead.length > 0) {
    return ahead;
  }
  return pages.slice(0, 1);
}

/** When the pages a refresh would ask again (`toRefresh`) were answered, the oldest of them;
 * null without pages. Pages whose options have all left do not age the lists. */
export function answeredAt(pages: readonly Page[], now: Epoch): Epoch | null {
  const asked = toRefresh(pages, now);
  return asked.length === 0 ? null : Math.min(...asked.map((p) => p.receivedAt));
}

/** What a new page added: how many options the lists did not hold yet. */
export function addedBy(before: Merged, after: Merged): number {
  return after.bets.length + after.official.length - before.bets.length - before.official.length;
}
