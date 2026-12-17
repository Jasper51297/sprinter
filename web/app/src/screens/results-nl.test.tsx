// The results, transfer detail and live mode in Dutch: the same recorded search, drawn with the
// Dutch dictionary (station names and train numbers stay as they are).
import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { BEST_BET, freshStore, renderApp, saveSearch } from '../test/helpers.tsx';

describe('results in Dutch', () => {
  it('lists the official options and the bets with Dutch labels and numbers', async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, hash: '#/results' });

    const official = await screen.findByRole('region', {
      name: 'Opties zoals de officiële planner',
    });
    expect(within(official).getAllByRole('link')[0]).toHaveTextContent('08:08 → 09:28');

    const bets = screen.getByRole('region', { name: 'Sprinter-gokken' });
    const cards = within(bets).getAllByRole('article');
    for (const card of cards) {
      expect(
        within(card).getByText('Schatting van Sprinter — geen NS-informatie'),
      ).toBeInTheDocument();
    }
    expect(
      within(cards[BEST_BET]!).getByText('15 min sneller als je hem haalt'),
    ).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText(/^Gratis gok/)).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('79% kans (redelijk)')).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('61 s (1–2 min)')).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('Speling')).toBeInTheDocument();
    expect(screen.queryByText(/Sprinter estimate/)).toBeNull();
  });

  it('shows the transfer detail in Dutch', async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, hash: `#/bet/${BEST_BET}/transfer/1` });

    expect(
      await screen.findByRole('heading', { name: 'Overstap in Rotterdam Centraal' }),
    ).toBeVisible();
    expect(screen.getByText('spoor 6 → spoor 14')).toBeInTheDocument();
    const table = screen.getByRole('table');
    for (const row of ['Uitstappen', 'Langs de perrons', 'Je reserve', 'Totaal nodig']) {
      expect(within(table).getByText(row)).toBeInTheDocument();
    }
    expect(within(table).getByText('(beste deur)')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Waar de tijd heen gaat' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Als je hem mist' })).toBeInTheDocument();
    expect(
      screen.getByText(/^De volgende veilige optie komt aan om \d\d:\d\d/),
    ).toBeInTheDocument();
    expect(screen.getByText(/ m\/s \(\d+,\d km\/u\)$/)).toBeInTheDocument();
  });

  it('shows live mode with the Dutch verdict word', async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, hash: `#/bet/${BEST_BET}/live/1` });

    expect(
      await screen.findByRole('heading', { name: 'Live: overstap in Rotterdam Centraal' }),
    ).toBeVisible();
    // No live data has arrived yet: the verdict is STALE, shown as OUD.
    expect(screen.getByTestId('verdict')).toHaveTextContent('OUD');
    expect(screen.getByText('Deuren sluiten over')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Live-modus verlaten' })).toBeInTheDocument();
  });
});
