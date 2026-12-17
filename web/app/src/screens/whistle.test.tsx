/**
 * Decision M11: a bet that only works by boarding after the whistle carries the same plain
 * warning on the results, the itinerary, the transfer detail and in live mode. In the sample
 * search, the fourth bet (Sprinter 5017 → Intercity 28529 at Rotterdam, 60 s to change, 59 s
 * needed) is such a bet.
 */
import type { SearchView, TransferLeg } from '@sprinter/contracts';
import { cleanup, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { boardsAfterWhistle, driverText, whistleWarning } from '../domain/present.ts';
import { BEST_BET, freshStore, renderApp, SAMPLE, saveSearch } from '../test/helpers.tsx';
import { buildLiveTarget } from './LiveScreen.tsx';

const RANKED = SAMPLE.result.aggressive;
/** The sample's one bet whose change needs boarding after the whistle (08:30 → 09:12). */
const WHISTLE_BET = RANKED.findIndex((it) =>
  it.legs.some((l) => l.kind === 'transfer' && boardsAfterWhistle(l)),
);

async function withSearch(view: SearchView = SAMPLE) {
  const store = await freshStore();
  await saveSearch(store, view);
  return store;
}

afterEach(() => cleanup());

describe('the whistle warning (M11)', () => {
  it('says it in plain words', () => {
    const leg = RANKED[WHISTLE_BET]!.legs[1] as TransferLeg;
    expect(boardsAfterWhistle(leg)).toBe(true);
    expect(driverText(leg.risk.drivers[0]!)).toBe(whistleWarning());
    expect(whistleWarning()).toBe(
      "You'd board after the whistle: NS doesn't allow this and the doors may already be closing.",
    );
    expect(
      RANKED.filter((it) => it.legs.some((l) => l.kind === 'transfer' && boardsAfterWhistle(l))),
    ).toHaveLength(1);
  });

  it('shows on the bet card, the itinerary and the transfer detail', async () => {
    const store = await withSearch();
    await renderApp({ store, hash: '#/results' });
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    const cards = within(bets).getAllByRole('article');
    expect(within(cards[WHISTLE_BET]!).getByText(whistleWarning())).toBeVisible();
    expect(within(cards[BEST_BET]!).queryByText(whistleWarning())).toBeNull();
    cleanup();

    await renderApp({ store, hash: `#/bet/${WHISTLE_BET}` });
    expect(await screen.findByText(whistleWarning())).toBeVisible();
    cleanup();

    await renderApp({ store, hash: `#/bet/${WHISTLE_BET}/transfer/1` });
    const notes = await screen.findAllByRole('note');
    expect(notes.some((n) => n.textContent === whistleWarning())).toBe(true);
    const risk = screen.getByRole('region', { name: 'What the chance depends on' });
    expect(within(risk).getByText(whistleWarning())).toBeInTheDocument();
  });

  it('shows in live mode, which follows the same profile setting', async () => {
    const store = await withSearch();
    await renderApp({ store, hash: `#/bet/${WHISTLE_BET}/live/1` });
    expect(await screen.findByTestId('whistle')).toHaveTextContent(whistleWarning());
  });

  it("live mode judges with your own estimate, not NS's official time", () => {
    const official = SAMPLE.result.baseline.find((it) =>
      it.legs.some((l) => l.kind === 'transfer'),
    )!;
    const index = official.legs.findIndex((l) => l.kind === 'transfer');
    const leg = official.legs[index] as TransferLeg;
    expect(leg.personalNeeded).not.toBeNull();
    expect(leg.needed.seconds).not.toBe(leg.personalNeeded!.seconds);
    const target = buildLiveTarget(official, leg, SAMPLE.lookup, { rail: 20 }, false)!;
    expect(target.neededS).toBe(leg.personalNeeded!.seconds);
    expect(target.doorLeadS).toBe(20);
    expect(target.respectDoorCloseLead).toBe(false);
  });
});
