/**
 * Decision M11: a bet that only works by boarding after the whistle carries the same plain
 * warning on the results, the itinerary, the transfer detail and in live mode.
 */
import { cleanup, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { MobilityProfile } from '@sprinter/engine';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { boardsAfterWhistle, driverText, WHISTLE_WARNING } from '../domain/present.ts';
import { rankAggressive } from '../domain/ranking.ts';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { freshStore, renderApp, T0 } from '../test/helpers.tsx';
import { buildLiveTarget } from './LiveScreen.tsx';

/** Brisk, but 82 s to get off: the best bet then has 15 s spare, less than the 20 s lead. */
const SLOW: MobilityProfile = { ...DEFAULT_PROFILES.brisk, alightS: 82 };

async function withSearch(profile: MobilityProfile) {
  const store = await freshStore();
  const engine = createFakeEngine(T0);
  const view = await engine.search({
    from: 'stoparea:sdm',
    to: 'stoparea:asd',
    departAfter: T0,
    windowS: 3600,
    profile,
    maxTransfers: 3,
  });
  await store.set('lastSearch', view);
  const best = rankAggressive(view.result.aggressive, null).ranked[0]!;
  return { store, engine, best };
}

afterEach(() => cleanup());

describe('the whistle warning (M11)', () => {
  it('says it in plain words', async () => {
    const { best } = await withSearch(SLOW);
    const leg = best.legs[1]!;
    if (leg.kind !== 'transfer') throw new Error('expected a transfer');
    expect(boardsAfterWhistle(leg)).toBe(true);
    expect(driverText(leg.risk.drivers[0]!)).toBe(WHISTLE_WARNING);
    expect(WHISTLE_WARNING).toBe(
      "You'd board after the whistle: NS doesn't allow this and the doors may already be closing.",
    );
  });

  it('shows on the bet card, the itinerary and the transfer detail', async () => {
    const { store, engine } = await withSearch(SLOW);
    await renderApp({ store, engine, hash: '#/results' });
    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    expect(
      within(within(bets).getAllByRole('article')[0]!).getByText(WHISTLE_WARNING),
    ).toBeVisible();
    cleanup();

    await renderApp({ store, engine, hash: '#/bet/0' });
    expect(await screen.findByText(WHISTLE_WARNING)).toBeVisible();
    cleanup();

    await renderApp({ store, engine, hash: '#/bet/0/transfer/1' });
    const notes = await screen.findAllByRole('note');
    expect(notes.some((n) => n.textContent === WHISTLE_WARNING)).toBe(true);
    const risk = screen.getByRole('region', { name: 'What the chance depends on' });
    expect(within(risk).getByText(WHISTLE_WARNING)).toBeInTheDocument();
  });

  it('shows in live mode, which follows the same profile setting', async () => {
    const { store, engine } = await withSearch(SLOW);
    await renderApp({ store, engine, hash: '#/bet/0/live/1' });
    expect(await screen.findByTestId('whistle')).toHaveTextContent(WHISTLE_WARNING);
  });

  it('never shows for a profile that respects the whistle', async () => {
    const { store, engine } = await withSearch({ ...SLOW, respectDoorCloseLead: true });
    await renderApp({ store, engine, hash: '#/results' });
    await screen.findByRole('region', { name: 'Sprinter bets' });
    expect(screen.queryByText(WHISTLE_WARNING)).toBeNull();
  });

  it("live mode judges with your own estimate, not NS's official time (review round 2)", async () => {
    const engine = createFakeEngine(T0);
    const view = await engine.search({
      from: 'stoparea:sdm',
      to: 'stoparea:asd',
      departAfter: T0,
      windowS: 3600,
      profile: DEFAULT_PROFILES.brisk,
      maxTransfers: 3,
    });
    const official = view.result.baseline.find((it) => it.legs.some((l) => l.kind === 'transfer'))!;
    const index = official.legs.findIndex((l) => l.kind === 'transfer');
    const leg = official.legs[index]!;
    if (leg.kind !== 'transfer') throw new Error('expected a transfer');
    expect(leg.personalNeeded).toBeDefined();
    expect(leg.needed.seconds).not.toBe(leg.personalNeeded!.seconds);
    const target = buildLiveTarget(official, leg, view.lookup, await engine.status(), false)!;
    expect(target.neededS).toBe(leg.personalNeeded!.seconds);
    expect(target.respectDoorCloseLead).toBe(false);
  });
});
