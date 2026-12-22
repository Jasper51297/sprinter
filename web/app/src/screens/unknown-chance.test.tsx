/**
 * Changes whose chance is unknown for a reason live data cannot settle: a walk over train tracks
 * at a level crossing (decision M21) and a bus boarded where its time is an estimate (decision
 * D32). A bet card shows the bet's own chance (decision M3), so one tight change with an unknown
 * chance makes the card say "Chance unknown" and why, never the chance of another change. Live
 * mode keeps its verdict on the slack and shows the warning beside it.
 */
import type {
  Itinerary,
  LiveStop,
  RideLeg,
  RiskDriver,
  SearchView,
  TransferLeg,
} from '@sprinter/contracts';
import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { BEST_BET, freshStore, renderApp, SAMPLE, saveSearch } from '../test/helpers.tsx';

/** The sample's best bet: one tight change at Rotterdam Centraal, 61 s to spare, 79 % chance. */
const BEST = SAMPLE.result.aggressive[BEST_BET]!;
const LEG = BEST.legs[1] as TransferLeg;
const ARR = (BEST.legs[0] as RideLeg).arrival;
const DEP = (BEST.legs[2] as RideLeg).departure;

const LEVEL_CROSSING: RiskDriver = {
  kind: 'level-crossing',
  code: 'level-crossing',
  params: {},
  detail:
    "this walk crosses train tracks at a level crossing: the barriers may close for the train you're running to, so the chance is not estimated",
};
const BUS_TIME: RiskDriver = {
  kind: 'bus-time-approximate',
  code: 'bus-time-approximate',
  params: {},
  detail:
    "the bus's time at this stop is an estimate: it may leave early, so the chance is not estimated",
};

/** `LEG` with its chance unknown for `reason`; over a level crossing when that is the reason. */
function unknownChange(reason: RiskDriver, over: Partial<TransferLeg> = {}): TransferLeg {
  const flags = reason.kind === 'level-crossing' ? (['level_crossing'] as const) : [];
  return {
    ...LEG,
    needed: { ...LEG.needed, safetyFlags: [...flags] },
    personalNeeded:
      LEG.personalNeeded === null ? null : { ...LEG.personalNeeded, safetyFlags: [...flags] },
    risk: { pMake: null, band: 'unknown', drivers: [reason, ...LEG.risk.drivers.slice(2)] },
    ...over,
  };
}

/** The best bet with a second change after the first: `second`, and the bet's chance `pMake`. */
function twoChanges(second: TransferLeg, pMake: number | null): Itinerary {
  return {
    ...BEST,
    legs: [BEST.legs[0]!, LEG, BEST.legs[2]!, second, BEST.legs[2]!],
    transfers: 2,
    bet: {
      ...BEST.bet!,
      pMake,
      expectedSavingS: pMake === null ? null : BEST.bet!.expectedSavingS,
    },
  };
}

/** The sample with its best bet replaced. */
function withBest(it: Itinerary): SearchView {
  return {
    ...SAMPLE,
    result: {
      ...SAMPLE.result,
      aggressive: SAMPLE.result.aggressive.map((x, i) => (i === BEST_BET ? it : x)),
    },
  };
}

async function bestCard(view: SearchView): Promise<HTMLElement> {
  const store = await freshStore();
  await saveSearch(store, view);
  await renderApp({ store, hash: '#/results' });
  const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
  return within(bets).getAllByRole('article')[BEST_BET]!;
}

afterEach(() => cleanup());

describe('the chance on a bet card', () => {
  it("is the bet's: unknown with a level crossing on a tight change with more slack", async () => {
    // The decisive change (least slack) has 79 %; the other tight one crosses the tracks.
    const second = unknownChange(LEVEL_CROSSING, { slackS: LEG.slackS + 60 });
    const card = await bestCard(withBest(twoChanges(second, null)));
    expect(within(card).getByText('Chance unknown')).toBeInTheDocument();
    expect(within(card).queryByText(/% chance/)).toBeNull();
    expect(within(card).getByText('61 s (1–2 min)')).toBeInTheDocument(); // the slack row
    expect(within(card).getByTestId('chance-why')).toHaveTextContent(
      "Why the chance is unknown: this walk crosses train tracks at a level crossing: the barriers may close for the train you're running to",
    );
    setLanguageChoice('nl');
    expect(await within(card).findByText('Kans onbekend')).toBeInTheDocument();
    expect(within(card).getByTestId('chance-why')).toHaveTextContent(
      'Waarom de kans onbekend is: deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen',
    );
  });

  it('is unknown with an onward bus at an estimated time, and says so', async () => {
    const second = unknownChange(BUS_TIME, { slackS: LEG.slackS + 60 });
    const card = await bestCard(withBest(twoChanges(second, null)));
    expect(within(card).getByText('Chance unknown')).toBeInTheDocument();
    expect(within(card).queryByText(/% chance/)).toBeNull();
    expect(within(card).getByTestId('chance-why')).toHaveTextContent(
      "Why the chance is unknown: the bus's time at this stop is an estimate: it may leave early, so the chance is not estimated",
    );
  });

  it("is the product the server sends, not the decisive change's", async () => {
    const second: TransferLeg = { ...LEG, slackS: LEG.slackS + 60 };
    const card = await bestCard(withBest(twoChanges(second, 0.62)));
    expect(within(card).getByText('62 % chance (low)')).toBeInTheDocument();
    expect(within(card).queryByText('79 % chance (medium)')).toBeNull();
    expect(within(card).queryByTestId('chance-why')).toBeNull();
  });

  it('stays known when only a relaxed change crosses the tracks (M3)', async () => {
    const relaxed = unknownChange(LEVEL_CROSSING, { tight: false, slackS: 900 });
    const card = await bestCard(withBest(twoChanges(relaxed, BEST.bet!.pMake)));
    expect(within(card).getByText('79 % chance (medium)')).toBeInTheDocument();
    expect(within(card).queryByTestId('chance-why')).toBeNull();
    // The walk's warning still shows on the card.
    expect(within(card).getByText(/Level crossing over train tracks/)).toBeInTheDocument();
  });
});

describe('live mode beside a chance that live data cannot settle', () => {
  beforeEach(() => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  /** Both trains on time, fetched at `now`. */
  function onTime(now: number): Response {
    const stop: LiveStop = {
      station_code: 'rtd',
      planned_arrival: null,
      actual_arrival: null,
      planned_departure: null,
      actual_departure: null,
      planned_platform: null,
      actual_platform: null,
      cancelled: false,
    };
    const train = (number: string, at: Partial<LiveStop>) => ({
      train_number: number,
      service_date: '20261214',
      fetched_at: now,
      source: 'ns',
      stops: [{ ...stop, ...at }],
    });
    return new Response(
      JSON.stringify({
        trains: [
          train('5019', { planned_arrival: ARR, actual_arrival: ARR }),
          train('28531', { planned_departure: DEP, actual_departure: DEP, planned_platform: '14' }),
        ],
      }),
    );
  }

  async function live(change: TransferLeg): Promise<void> {
    const store = await freshStore();
    const it: Itinerary = { ...BEST, legs: [BEST.legs[0]!, change, BEST.legs[2]!] };
    await saveSearch(store, withBest(it));
    const now = ARR - 120;
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>(() => Promise.resolve(onTime(now))),
    );
    await renderApp({ store, now: () => now, hash: `#/bet/${BEST_BET}/live/1` });
    await act(() => vi.advanceTimersByTimeAsync(0));
  }

  it('keeps GO over a level crossing and shows the warning with it, in Dutch too', async () => {
    await live(unknownChange(LEVEL_CROSSING));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    expect(screen.getByTestId('warning-level-crossing')).toHaveTextContent(
      "This walk crosses train tracks at a level crossing: the barriers may close for the train you're running to. Chance unknown.",
    );
    expect(screen.queryByTestId('warning-bus-time-approximate')).toBeNull();
    setLanguageChoice('nl');
    expect(await screen.findByTestId('warning-level-crossing')).toHaveTextContent(
      'Deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen. Kans onbekend.',
    );
  });

  it('shows that an onward bus may leave early', async () => {
    await live(unknownChange(BUS_TIME));
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    expect(screen.getByTestId('warning-bus-time-approximate')).toHaveTextContent(
      "The bus's time at this stop is an estimate: it may leave early. Chance unknown.",
    );
    expect(screen.queryByTestId('warning-level-crossing')).toBeNull();
  });

  it('shows no warning on a change without either', async () => {
    await live(LEG);
    await waitFor(() => expect(screen.getByTestId('verdict')).toHaveTextContent(/^GO$/));
    expect(screen.queryByTestId('warning-level-crossing')).toBeNull();
    expect(screen.queryByTestId('warning-bus-time-approximate')).toBeNull();
  });
});
