/**
 * Coach advice (decision D30): the itinerary asks once on opening and shows each change's coach
 * and the chance worked out from the trains' positions; the transfer detail shows where to ride;
 * live mode shows one coach line and names the trains in a re-estimate. Without advice (no NS
 * key, a failure) the screens look as they do without it.
 */
import type {
  Assumption,
  CoachView,
  Itinerary,
  LiveResponse,
  RideLeg,
  TransferLeg,
} from '@sprinter/contracts';
import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiFailure } from '../engine/http.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { RETRY_MS } from '../live/coach.ts';
import { BEST_BET, freshStore, renderApp, SAMPLE, saveSearch } from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

const BEST = SAMPLE.result.aggressive[BEST_BET]!;
const LEG = BEST.legs[1] as TransferLeg;
const ARR = (BEST.legs[0] as RideLeg).arrival;

const COACH: Assumption = {
  code: 'coach',
  params: { coach: 3, coaches: 6, unit: 1, units: 2, source: 'stop-board' },
  text: 'assumes you ride in coach 3 of 6 …',
};

/** The server's answer for the best bet: 12 s more on the platforms, a lower chance. */
function refined(): CoachView {
  const needed = {
    ...LEG.needed,
    seconds: LEG.needed.seconds + 12,
    breakdown: { ...LEG.needed.breakdown, onPlatform: LEG.needed.breakdown.onPlatform + 12 },
    assumptions: [COACH, ...LEG.needed.assumptions.filter((a) => a.code !== 'best-door')],
  };
  const leg: TransferLeg = {
    ...LEG,
    needed,
    personalNeeded: needed,
    slackS: LEG.slackS - 12,
    risk: { ...LEG.risk, pMake: 0.42, band: 'low' },
  };
  const itinerary: Itinerary = {
    ...BEST,
    legs: [BEST.legs[0]!, leg, BEST.legs[2]!],
    bet: BEST.bet === null ? null : { ...BEST.bet, pMake: 0.42 },
  };
  return {
    itinerary,
    changes: [
      {
        leg: 1,
        advice: {
          coach: 3,
          coaches: 6,
          unit: 1,
          units: 2,
          source: 'stop-board',
          doorToPathM: 12.4,
        },
        unavailable: null,
      },
    ],
    updated: true,
  };
}

async function withSearch() {
  const store = await freshStore();
  await saveSearch(store);
  return store;
}

afterEach(() => {
  cleanup();
  setLanguageChoice('auto');
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('coach advice', () => {
  it('shows each change’s coach and the chance from the trains’ positions', async () => {
    const store = await withSearch();
    const engine = fixtureEngine({ coach: async () => refined() });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}` });

    expect(await screen.findByText('coach 3/6')).toBeVisible();
    expect(screen.getByTestId('coach-updated')).toHaveTextContent(
      "Updated with the train's position.",
    );
    expect(screen.getByText(/42 % chance \(low\)/)).toBeInTheDocument();
    expect(engine.coaches).toHaveLength(1);
    const asked = engine.coaches[0]!;
    expect(asked.itinerary).toEqual(BEST);
    expect(asked.snapshotId).toBe(SAMPLE.snapshotId);
    expect(asked.windowStart).toBe(SAMPLE.result.window!.start);
    expect(asked.deadline).toBeNull();
    expect(asked.profileId).toBe('running');
  });

  it('shows where to ride on the transfer detail, from the same answer', async () => {
    const store = await withSearch();
    const engine = fixtureEngine({ coach: async () => refined() });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}` });
    await screen.findByText('coach 3/6');
    cleanup();
    // The answer belongs to the itinerary object, which a fresh render reads again from the
    // phone: a new answer is asked for once there too.
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}/transfer/1` });
    const block = await screen.findByRole('region', { name: 'Where to ride' });
    expect(
      within(block).getByText('Ride in coach 3 of 6, counted from the front (front unit)'),
    ).toBeVisible();
    expect(
      within(block).getByText('Its nearest door is 12 m from where your path leaves the platform.'),
    ).toBeVisible();
    expect(
      within(block).getByText('Estimated from the stop boards (OpenStreetMap).'),
    ).toBeVisible();
    const table = screen.getByRole('table');
    expect(
      within(table).getByRole('rowheader', { name: /Along the platforms.*from coach 3 of 6/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/assumes you ride in coach 3 of 6, counted from the front/),
    ).toBeVisible();
    expect(screen.queryByText(/assumes you are at the best door/)).toBeNull();
  });

  it('says when a change no longer fits, and which coach the next change needs', async () => {
    const view = refined();
    const leg = view.itinerary.legs[1] as TransferLeg;
    const short: TransferLeg = {
      ...leg,
      slackS: -7,
      needed: {
        ...leg.needed,
        assumptions: [
          ...leg.needed.assumptions,
          {
            code: 'onward-door',
            params: { source: 'ns', unit: null, units: 2, coach: 4 },
            text: 'assumes you board …',
          },
        ],
      },
      risk: {
        pMake: 0.3,
        band: 'low',
        drivers: [
          {
            kind: 'estimate-short',
            code: 'estimate-short',
            detail: 'your estimate needs 7 s more …',
            params: { shortS: 7 },
          },
          ...leg.risk.drivers,
        ],
      },
    };
    const answer: CoachView = {
      ...view,
      itinerary: {
        ...view.itinerary,
        legs: [BEST.legs[0]!, short, BEST.legs[2]!],
        worstSlackBand: 4,
      },
    };
    const store = await withSearch();
    const engine = fixtureEngine({ coach: async () => answer });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}/transfer/1` });
    expect(await screen.findByText(/−7 s \(does not fit\)/)).toBeVisible();
    expect(
      screen.getByText('your estimate needs 7 s more than the time available'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/at its door nearest the path of coach 4, which your next change needs/),
    ).toBeVisible();
  });

  it('in Dutch', async () => {
    setLanguageChoice('nl');
    const store = await withSearch();
    const engine = fixtureEngine({ coach: async () => refined() });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}/transfer/1` });
    const block = await screen.findByRole('region', { name: 'Waar in de trein' });
    expect(
      within(block).getByText(
        'Zit in rijtuig 3 van 6, geteld vanaf de voorkant (voorste treinstel)',
      ),
    ).toBeVisible();
    expect(within(block).getByText('Geschat uit de stopborden (OpenStreetMap).')).toBeVisible();
    expect(
      screen.getByText(/gaat ervan uit dat je in rijtuig 3 van 6 zit, geteld vanaf de voorkant/),
    ).toBeVisible();
  });

  it('hides without a word when the server has no NS key, and does not ask again', async () => {
    const store = await withSearch();
    const engine = fixtureEngine();
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}` });
    await waitFor(() => expect(engine.coaches).toHaveLength(1));
    expect(screen.queryByText(/coach \d\/\d/)).toBeNull();
    expect(screen.queryByTestId('coach-updated')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    cleanup();
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}/transfer/1` });
    await screen.findByRole('table');
    expect(screen.queryByRole('region', { name: 'Where to ride' })).toBeNull();
    expect(screen.getByText(/assumes you are at the best door/)).toBeVisible();
  });

  it('tries once more after a failure, then hides', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] });
    const store = await withSearch();
    const engine = fixtureEngine({
      coach: async () => {
        throw new ApiFailure('server', 'boom', 500, 'failed');
      },
    });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}` });
    await waitFor(() => expect(engine.coaches).toHaveLength(1));
    await act(() => vi.advanceTimersByTimeAsync(RETRY_MS));
    await waitFor(() => expect(engine.coaches).toHaveLength(2));
    await act(() => vi.advanceTimersByTimeAsync(RETRY_MS * 4));
    expect(engine.coaches).toHaveLength(2);
    expect(screen.queryByText(/coach \d\/\d/)).toBeNull();
  });

  it('keeps what it shows when the server is busy, and asks once more', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] });
    const store = await withSearch();
    let calls = 0;
    const engine = fixtureEngine({
      coach: async () => {
        calls += 1;
        if (calls === 1) {
          throw new ApiFailure('rate-limited', 'busy', 429, 'rate-limited', 3);
        }
        return refined();
      },
    });
    await renderApp({ store, engine, hash: `#/bet/${BEST_BET}` });
    await waitFor(() => expect(engine.coaches).toHaveLength(1));
    expect(screen.queryByText('coach 3/6')).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(await screen.findByText('coach 3/6')).toBeVisible();
    expect(engine.coaches).toHaveLength(2);
  });

  it('shows one line in live mode and names the trains in a re-estimate', async () => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    const store = await withSearch();
    const now = ARR - 120;
    const live: LiveResponse = {
      trains: [
        {
          train_number: '28531',
          service_date: '20261214',
          fetched_at: now,
          source: 'ns',
          stops: [
            {
              station_code: 'rtd',
              planned_arrival: null,
              actual_arrival: null,
              planned_departure: (BEST.legs[2] as RideLeg).departure,
              actual_departure: null,
              planned_platform: '14',
              actual_platform: '15',
              cancelled: false,
            },
          ],
        },
      ],
    };
    vi.stubGlobal('fetch', () => Promise.resolve(new Response(JSON.stringify(live))));
    const engine = fixtureEngine({ coach: async () => refined() });
    await renderApp({ store, engine, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    expect(await screen.findByTestId('coach')).toHaveTextContent(
      'Ride in coach 3 of 6, counted from the front (front unit)',
    );
    await waitFor(() => expect(engine.reestimates.length).toBeGreaterThan(0));
    const last = engine.reestimates[engine.reestimates.length - 1]!;
    expect(last.trainNumbers).toEqual(['5019', '28531']);
    expect(last.serviceDate).toBe('20261214');
    // Asked again after two minutes, not before.
    const asked = engine.coaches.length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(engine.coaches).toHaveLength(asked);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(engine.coaches).toHaveLength(asked + 1);
  });
});
