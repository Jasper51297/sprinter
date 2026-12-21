// Arriving by a time (decision D24): the toggle, no "Now", a time an hour ahead to start from,
// the request (arriveBy, the 3-hour window), and the results' wording: the latest official
// options, "leave X min later", how late you arrive if you miss it or that you are still on
// time, and an honest line when no official option arrives in time. In Dutch too.
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { SEARCH_LIMITS, type Itinerary, type SearchView } from '@sprinter/contracts';
import { expectedText, gainText, missText } from '../components/Options.tsx';
import { amsterdamToEpoch, formatClock } from '../domain/time.ts';
import { setLanguageChoice, t } from '../i18n/index.ts';
import { SAMPLE_ARRIVE_BY, SAMPLE_DEADLINE } from '../test/fixtures.ts';
import { freshStore, renderApp, saveSearch } from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

const BET = SAMPLE_ARRIVE_BY.result.aggressive[0] as Itinerary;

async function pickStations(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('ut');
  await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
}

describe('the bet wording when arriving by a time', () => {
  it('says how much later you leave and how late you arrive if you miss it', () => {
    expect(BET.savingS).toBe(240);
    expect(BET.bet?.lateIfMissedS).toBe(720);
    expect(gainText(BET, 'arrive-by')).toBe('Leave 4 min later if you make it');
    expect(missText(BET, 'arrive-by')).toBe('You arrive 12 min late');
    expect(expectedText(BET, 'arrive-by')).toBe('17 s worse on average, lateness counted');
  });

  it('says "still on time", "unknown", and when no official option arrives in time', () => {
    const bet = BET.bet;
    if (bet === null) {
      throw new Error('the sample bet has its figures');
    }
    const onTime: Itinerary = { ...BET, bet: { ...bet, lateIfMissedS: -60 } };
    expect(missText(onTime, 'arrive-by')).toBe('Still on time');
    expect(missText({ ...BET, bet: { ...bet, lateIfMissedS: 0 } }, 'arrive-by')).toBe(
      'Still on time',
    );
    expect(missText({ ...BET, bet: { ...bet, lateIfMissedS: null } }, 'arrive-by')).toBe(
      'How late is unknown',
    );
    const noOfficial: Itinerary = {
      ...BET,
      savingS: null,
      bet: { ...bet, savingIfMadeS: null, expectedSavingS: null, costIfMissedVsBaselineS: null },
    };
    expect(gainText(noOfficial, 'arrive-by')).toBe('No official option arrives in time');
    expect(expectedText(noOfficial, 'arrive-by')).toBe('Unknown (chance unknown)');
    setLanguageChoice('nl');
    expect(gainText(BET, 'arrive-by')).toBe('4 min later vertrekken als je hem haalt');
    expect(missText(BET, 'arrive-by')).toBe('Je komt 12 min te laat');
    expect(missText(onTime, 'arrive-by')).toBe('Je bent nog op tijd');
    expect(gainText(noOfficial, 'arrive-by')).toBe('Geen officiële optie komt op tijd aan');
  });
});

describe('an arrive-by search with no official option', () => {
  it('says how many hours were searched, singular and plural', () => {
    expect(t('results.noBaselineArriveBy', { count: 3 })).toBe(
      'No official option arrives in time in the 3 hours before.',
    );
    expect(t('results.noBaselineArriveBy', { count: 1 })).toBe(
      'No official option arrives in time in the hour before.',
    );
    setLanguageChoice('nl');
    expect(t('results.noBaselineArriveBy', { count: 1 })).toBe(
      'Geen officiële optie komt op tijd aan in het uur ervoor.',
    );
  });
});

describe('an arrive-by answer that is empty for a reason', () => {
  const emptied = (reason: 'past' | 'unreachable'): SearchView => ({
    ...SAMPLE_ARRIVE_BY,
    result: {
      ...SAMPLE_ARRIVE_BY.result,
      baseline: [],
      aggressive: [],
      arriveByEmpty: reason,
      window: null,
    },
  });

  it.each([
    [
      'past',
      'Nothing leaving now or later arrives by 09:00. Choose a later time, or leave after a time instead.',
    ],
    ['unreachable', 'No rides of the modes chosen in Settings connect these two stations.'],
  ] as const)('%s: says why, instead of empty lists', async (reason, text) => {
    const store = await freshStore();
    await saveSearch(store, emptied(reason));
    await renderApp({ store, hash: '#/results' });
    expect(await screen.findByTestId('arrive-by-empty')).toHaveTextContent(text);
    expect(screen.queryByRole('heading', { name: 'Sprinter bets' })).toBeNull();
    expect(screen.queryByText(/No official option arrives in time/)).toBeNull();
    expect(screen.queryByText(/every option shown has left/)).toBeNull();
  });

  it('is in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    await saveSearch(store, emptied('past'));
    await renderApp({ store, hash: '#/results' });
    expect(await screen.findByTestId('arrive-by-empty')).toHaveTextContent(
      'Niets dat nu of later vertrekt, komt uiterlijk 09:00 aan.',
    );
  });

  it('says which departures were searched', async () => {
    const store = await freshStore();
    await saveSearch(store, SAMPLE_ARRIVE_BY);
    await renderApp({ store, hash: '#/results' });
    const searched = SAMPLE_ARRIVE_BY.result.window;
    if (searched === null) {
      throw new Error('the sample has its window');
    }
    expect(
      await screen.findByText(
        `Arrive by 14 Dec 09:00 · profile Running · searched departures ${formatClock(searched.start)}–${formatClock(searched.end)}`,
      ),
    ).toBeInTheDocument();
  });
});

describe('arriving by a time', () => {
  it('offers no "Now", starts an hour ahead, and asks the server for the deadline', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await renderApp({ engine });
    await user.click(await screen.findByRole('radio', { name: 'Arrive by' }));
    const days = screen.getByRole('radiogroup', { name: 'Day' });
    expect(within(days).queryByRole('radio', { name: 'Now' })).toBeNull();
    expect(within(days).getByRole('radio', { name: /Today/ })).toBeChecked();
    // 07:55 now: an hour ahead is 08:55.
    expect(screen.getByLabelText('Hour')).toHaveValue('8');
    expect(screen.getByLabelText('Minute')).toHaveValue('55');
    await user.selectOptions(screen.getByLabelText('Hour'), '9');
    await user.selectOptions(screen.getByLabelText('Minute'), '00');
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    const request = engine.searches[0];
    expect(request?.arriveBy).toBe(amsterdamToEpoch(2026, 12, 14, 9, 0));
    expect(request?.arriveBy).toBe(SAMPLE_DEADLINE);
    expect(request).not.toHaveProperty('departAfter');
    expect(request?.windowS).toBe(SEARCH_LIMITS.defaultArriveByWindowS);

    expect(screen.getByText(/^Arrive by 14 Dec 09:00 · profile Running/)).toBeInTheDocument();
    expect(
      screen.getByText(/^The latest options that arrive in time with NS change times/),
    ).toBeInTheDocument();
    const card = screen.getAllByRole('article')[0];
    expect(card).toHaveTextContent('08:14 → 08:57');
    expect(card).toHaveTextContent('Leave 4 min later if you make it');
    expect(card).toHaveTextContent('If missedYou arrive 12 min late');
    expect(card).toHaveTextContent('Sprinter estimate — not NS information');

    // The option itself.
    await user.click(within(card as HTMLElement).getByRole('link'));
    expect(await screen.findByText('Leave later')).toBeInTheDocument();
    expect(screen.getByText('You arrive 12 min late')).toBeInTheDocument();

    // Refresh asks the same arrive-by question.
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await screen.findByText(/Updated 0 s ago/);
    expect(engine.searches[1]).toMatchObject({ arriveBy: SAMPLE_DEADLINE, windowS: 10800 });
    expect(engine.searches[1]).not.toHaveProperty('departAfter');
  });

  it('is in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByRole('radio', { name: 'Aankomst' }));
    await user.click(await screen.findByLabelText('Van'));
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('Naar'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    await user.click(screen.getByRole('button', { name: 'Zoeken' }));
    await screen.findByRole('heading', { name: 'Sprinter-gokken' });
    expect(screen.getByText(/^Aankomst uiterlijk 14 dec 08:55/)).toBeInTheDocument();
    const card = screen.getAllByRole('article')[0];
    expect(card).toHaveTextContent('4 min later vertrekken als je hem haalt');
    expect(card).toHaveTextContent('Je komt 12 min te laat');
  });
});
