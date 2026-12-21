// @vitest-environment node
// Earlier and later options (decision M20): the pages of one search merged in departure order
// without repeating an itinerary, the departures they considered, the request for the next page
// (never before the server's clock), and the question of a page asked again.
import type { Itinerary, SearchView } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { SAMPLE, SAMPLE_ARRIVE_BY, shiftAnswer, shiftItinerary } from '../test/fixtures.ts';
import {
  MAX_PAGES,
  PAGE_S,
  answeredAt,
  chosenModes,
  considered,
  cutByClock,
  earlierPossible,
  mergePages,
  pageRequest,
  pagesFull,
  requestOf,
  ridesKey,
  toRefresh,
  withPage,
  type Page,
} from './pages.ts';

const HOUR = 3600;

/** `it` `by` seconds later, on other trips (so it is another itinerary). */
const later = (it: Itinerary, by: number): Itinerary => shiftItinerary(it, by);

/** The sample's answer `by` seconds on (an hour by default), on other trips. */
const hourLater = (view: SearchView = SAMPLE, by: number = HOUR): SearchView =>
  shiftAnswer(view, by);

const page = (view: SearchView, receivedAt = 0): Page => ({ view, receivedAt });
const departures = (list: readonly { it: Itinerary }[]): number[] =>
  list.map((o) => o.it.departure);

describe('merging pages', () => {
  it('shows one page exactly as the server ordered it', () => {
    const reversed: SearchView = {
      ...SAMPLE,
      result: { ...SAMPLE.result, baseline: [...SAMPLE.result.baseline].reverse() },
    };
    const merged = mergePages([page(reversed)]);
    expect(merged.official.map((o) => o.it)).toEqual(reversed.result.baseline);
    expect(merged.bets.map((o) => o.it)).toEqual(SAMPLE.result.aggressive);
    expect(merged.bets.every((o) => o.view === reversed)).toBe(true);
  });

  it('interleaves later and earlier pages by departure, each option with its own answer', () => {
    const next = hourLater();
    const before = hourLater(SAMPLE, -HOUR);
    const merged = mergePages([page(SAMPLE), page(next), page(before)]);
    const all = [before, SAMPLE, next].flatMap((v) => v.result.baseline.map((it) => it.departure));
    expect(departures(merged.official)).toEqual([...all].sort((a, b) => a - b));
    expect(merged.bets).toHaveLength(3 * SAMPLE.result.aggressive.length);
    expect(merged.bets[0]?.view).toBe(before);
    expect(merged.bets.at(-1)?.view).toBe(next);
  });

  it('never repeats an itinerary already shown: the page that showed it first keeps it', () => {
    const again: SearchView = { ...SAMPLE, snapshotId: 'another-snapshot' };
    const merged = mergePages([page(SAMPLE), page(again)]);
    expect(merged.official).toHaveLength(SAMPLE.result.baseline.length);
    expect(merged.bets).toHaveLength(SAMPLE.result.aggressive.length);
    expect(merged.official.every((o) => o.view === SAMPLE)).toBe(true);
  });

  it('tells itineraries apart by their rides: trips and boarding and alighting platforms', () => {
    const it = SAMPLE.result.aggressive[0];
    expect(it).toBeDefined();
    if (it === undefined) {
      return;
    }
    expect(ridesKey(it, SAMPLE.lookup)).toBe(ridesKey({ ...it, departure: 0 }, SAMPLE.lookup));
    expect(ridesKey(later(it, 60), SAMPLE.lookup)).not.toBe(ridesKey(it, SAMPLE.lookup));
  });
});

describe('the next page', () => {
  const window = SAMPLE.result.window;
  const first = SAMPLE.result.baseline[0]?.departure ?? 0;

  it('starts after the last departure considered and ends before the first', () => {
    expect(window).not.toBeNull();
    // Leaving after: the window was searched in full, so it counts with the options.
    expect(considered([page(SAMPLE)])).toEqual({
      start: Math.min(window?.start ?? 0, first),
      end: window?.end,
    });
    const modes = ['bus', 'rail'] as const;
    const asked: SearchView = { ...SAMPLE, query: { ...SAMPLE.query, modes: [...modes] } };
    const common = {
      from: SAMPLE.query.from,
      to: SAMPLE.query.to,
      maxTransfers: SAMPLE.query.maxTransfers,
      profileId: SAMPLE.query.profile.id,
      modes: [...modes],
    };
    expect(pageRequest([page(asked)], 'later')).toEqual({
      ...common,
      departAfter: window?.end,
      earlierS: 0,
      windowS: PAGE_S,
    });
    // Earlier: the hour before, the server's clock deciding how far back (decision M17).
    expect(pageRequest([page(asked)], 'earlier')).toEqual({
      ...common,
      departAfter: window?.start,
      earlierS: PAGE_S,
      windowS: 0,
    });
    // After a Later page, Later goes on from its end.
    const next = hourLater();
    expect(pageRequest([page(asked), page(next)], 'later')?.departAfter).toBe(
      next.result.window?.end,
    );
  });

  it('goes around the options of an arrive-by answer, leaving after', () => {
    const deps = [...SAMPLE_ARRIVE_BY.result.baseline, ...SAMPLE_ARRIVE_BY.result.aggressive].map(
      (it) => it.departure,
    );
    expect(considered([page(SAMPLE_ARRIVE_BY)])).toEqual({
      start: Math.min(...deps),
      end: Math.max(...deps),
    });
    const request = pageRequest([page(SAMPLE_ARRIVE_BY)], 'later');
    expect(request).toMatchObject({ departAfter: Math.max(...deps), windowS: PAGE_S });
    expect(request).not.toHaveProperty('arriveBy');
    // Without an option, its window is the span.
    const none: SearchView = {
      ...SAMPLE_ARRIVE_BY,
      result: { ...SAMPLE_ARRIVE_BY.result, baseline: [], aggressive: [] },
    };
    expect(considered([page(none)])).toEqual(SAMPLE_ARRIVE_BY.result.window);
    const unreachable: SearchView = {
      ...none,
      result: { ...none.result, window: null, arriveByEmpty: 'unreachable' },
    };
    expect(pageRequest([page(unreachable)], 'later')).toBeNull();
    expect(pageRequest([], 'later')).toBeNull();
  });

  it('knows when the clock cut a window, and then searches nothing earlier', () => {
    expect(cutByClock(SAMPLE)).toBe(false);
    expect(earlierPossible([page(SAMPLE)])).toBe(true);
    // An Earlier page the server started at its clock (07:40 instead of 07:00).
    const at = (window?.start ?? 0) - 20 * 60;
    const earlier: SearchView = {
      ...SAMPLE,
      query: { ...SAMPLE.query, departAfter: window?.start ?? 0, earlierS: HOUR, windowS: 0 },
      result: {
        ...SAMPLE.result,
        window: { start: at, end: window?.start ?? 0 },
        baseline: [],
        aggressive: [],
      },
    };
    expect(cutByClock(earlier)).toBe(true);
    expect(earlierPossible([page(SAMPLE), page(earlier)])).toBe(false);
    // Arriving by: cut when the window is shorter than asked.
    expect(cutByClock(SAMPLE_ARRIVE_BY)).toBe(false);
    const w = SAMPLE_ARRIVE_BY.result.window;
    const clipped: SearchView = {
      ...SAMPLE_ARRIVE_BY,
      result: { ...SAMPLE_ARRIVE_BY.result, window: w && { start: w.start + 600, end: w.end } },
    };
    expect(cutByClock(clipped)).toBe(true);
    // Its options (from 07:38) lie well after the cut (05:31): leaving after, the hour before
    // them may still hold some.
    expect(earlierPossible([page(clipped)])).toBe(true);
  });
});

describe('asking a page again', () => {
  it('asks the same question: stations, time, window, profile, changes and modes', () => {
    expect(requestOf(SAMPLE)).toEqual({
      from: SAMPLE.query.from,
      to: SAMPLE.query.to,
      departAfter: SAMPLE.query.departAfter,
      earlierS: SAMPLE.query.earlierS,
      windowS: SAMPLE.query.windowS,
      maxTransfers: SAMPLE.query.maxTransfers,
      profileId: SAMPLE.query.profile.id,
      modes: null,
    });
    expect(requestOf(SAMPLE_ARRIVE_BY)).toEqual({
      from: SAMPLE_ARRIVE_BY.query.from,
      to: SAMPLE_ARRIVE_BY.query.to,
      arriveBy: SAMPLE_ARRIVE_BY.query.arriveBy,
      windowS: SAMPLE_ARRIVE_BY.query.windowS,
      maxTransfers: SAMPLE_ARRIVE_BY.query.maxTransfers,
      profileId: SAMPLE_ARRIVE_BY.query.profile.id,
      modes: null,
    });
    expect(chosenModes(['rail'])).toEqual(['rail']);
    expect(chosenModes([])).toBeNull();
    expect(chosenModes(undefined)).toBeNull();
  });
});

describe('how many pages, and which a refresh asks again', () => {
  const options = (view: SearchView) => [...view.result.baseline, ...view.result.aggressive];
  const lastDeparture = (view: SearchView) => Math.max(...options(view).map((it) => it.departure));
  const firstDeparture = (view: SearchView) => Math.min(...options(view).map((it) => it.departure));

  it('holds the first answer and five more', () => {
    expect(MAX_PAGES).toBe(6);
    const pages = (n: number) =>
      Array.from({ length: n }, (_, i) => page(hourLater(SAMPLE, i * HOUR)));
    expect(pagesFull(pages(5))).toBe(false);
    expect(pagesFull(pages(6))).toBe(true);
    expect(pagesFull(pages(7))).toBe(true);
    // A full search asks for no further page.
    expect(pagesFull([])).toBe(false);
    // An answer that arrives after the search filled up meanwhile is not added.
    const extra = page(hourLater(SAMPLE, 9 * HOUR));
    expect(withPage(pages(5), extra)).toHaveLength(6);
    expect(withPage(pages(5), extra)?.[5]).toBe(extra);
    expect(withPage(pages(6), extra)).toBeNull();
  });

  it('asks again only the pages that still hold an option leaving at or after now', () => {
    const first = page(SAMPLE, 100);
    const second = page(hourLater(), 200);
    const third = page(hourLater(SAMPLE, 2 * HOUR), 300);
    const pages = [first, second, third];
    const early = firstDeparture(SAMPLE) - 60;
    expect(toRefresh(pages, early)).toEqual(pages);
    expect(answeredAt(pages, early)).toBe(100);
    // Every option of the first page has left: only the others are asked, and only they age
    // the lists.
    const gone = lastDeparture(SAMPLE) + 1;
    expect(toRefresh(pages, gone)).toEqual([second, third]);
    expect(answeredAt(pages, gone)).toBe(200);
    // An option leaving exactly now still counts.
    expect(toRefresh(pages, lastDeparture(SAMPLE))).toEqual(pages);
    // A page without any option is asked only when nothing else is.
    const empty = page({ ...SAMPLE, result: { ...SAMPLE.result, baseline: [], aggressive: [] } });
    expect(toRefresh([first, empty], early)).toEqual([first]);
  });

  it('asks the first page alone when every option has left, so Refresh still asks', () => {
    const first = page(SAMPLE, 100);
    const second = page(hourLater(), 200);
    const after = lastDeparture(hourLater()) + 1;
    expect(toRefresh([first, second], after)).toEqual([first]);
    expect(answeredAt([first, second], after)).toBe(100);
    expect(toRefresh([], after)).toEqual([]);
    expect(answeredAt([], after)).toBeNull();
  });
});
