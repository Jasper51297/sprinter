// "Use my location" in the station fields (decision D26): the nearest stop and the nearest train
// station are worked out on the phone and the position is never sent; a refused or missing
// position is said plainly. Also: a station found by another name it is known by (an alias).
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { STATIONS } from '../test/fixtures.ts';
import { freshStore, renderApp } from '../test/helpers.tsx';
import { fixtureEngine, memoryAccounts } from '../test/server.ts';

const POSITION = { latitude: 51.9215, longitude: 4.40895 };
const ERRORS = { PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 };

/** A browser position the test controls: a position, or an error code. */
function fakeGeolocation(answer: { code: number } | null) {
  const asked: unknown[] = [];
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: {
      getCurrentPosition(
        ok: (p: { coords: typeof POSITION }) => void,
        fail: (e: { code: number } & typeof ERRORS) => void,
        options: unknown,
      ) {
        asked.push(options);
        if (answer === null) {
          ok({ coords: POSITION });
        } else {
          fail({ ...ERRORS, ...answer });
        }
      },
    },
  });
  return asked;
}

afterEach(() => {
  Reflect.deleteProperty(navigator, 'geolocation');
});

describe('use my location', () => {
  it('picks the nearest stop, offers the nearest train station, and sends only the station', async () => {
    const user = userEvent.setup();
    const asked = fakeGeolocation(null);
    const engine = fixtureEngine();
    const accounts = memoryAccounts();
    const store = await freshStore();
    await renderApp({ engine, accounts, store });
    await user.click(await screen.findByLabelText('From'));
    await user.click(screen.getByRole('option', { name: 'Use my location' }));
    expect(asked).toHaveLength(1);
    // The nearest stop is a bus stop; the nearest train station is offered next to it.
    expect(screen.getByLabelText('From')).toHaveValue('Schiedam, Broersvest');
    expect(screen.getByText('Nearest stop: Schiedam, Broersvest, 10 m away.')).toBeVisible();
    await user.click(
      screen.getByRole('button', {
        name: 'Use the nearest train station: Schiedam Centrum, 30 m away',
      }),
    );
    expect(screen.getByLabelText('From')).toHaveValue('Schiedam Centrum');
    expect(screen.getByText('Nearest station: Schiedam Centrum, 30 m away.')).toBeVisible();
    expect(screen.queryByRole('button', { name: /nearest train station/ })).toBeNull();
    expect(
      screen.getByText(
        'Your location stays on this phone: only the station goes to your Sprinter server.',
      ),
    ).toBeVisible();
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(engine.searches[0]?.from).toBe('stoparea:17964');
    // The position appears in nothing the app sent, nor in anything it keeps on the phone
    // (the requests in full are checked by the browser test, e2e/location.spec.ts).
    const POSITION = /51\.92|4\.40|latitude|longitude/;
    const sent = JSON.stringify([engine.searches, accounts.calls, accounts.favouriteWrites]);
    expect(sent).not.toMatch(POSITION);
    const keys = ['lastSearch', 'recentStations', 'language', 'installHint'] as const;
    const kept = await Promise.all(keys.map((k) => store.get(k)));
    expect(kept[1]).toBeDefined();
    expect(JSON.stringify(kept)).not.toMatch(POSITION);
  });

  it('works from the keyboard: the first option of the empty field', async () => {
    const user = userEvent.setup();
    fakeGeolocation(null);
    await renderApp();
    await user.click(await screen.findByLabelText('To'));
    await user.keyboard('{ArrowDown}{Enter}');
    expect(screen.getByLabelText('To')).toHaveValue('Schiedam, Broersvest');
  });

  it('says "nearest station" with no other button when the nearest stop is a train station', async () => {
    const user = userEvent.setup();
    fakeGeolocation(null);
    const engine = fixtureEngine({
      stations: STATIONS.filter((s) => s.name !== 'Schiedam, Broersvest'),
    });
    await renderApp({ engine });
    await user.click(await screen.findByLabelText('From'));
    await user.click(screen.getByRole('option', { name: 'Use my location' }));
    expect(screen.getByLabelText('From')).toHaveValue('Schiedam Centrum');
    expect(screen.getByText('Nearest station: Schiedam Centrum, 30 m away.')).toBeVisible();
    expect(screen.queryByRole('button', { name: /nearest train station/ })).toBeNull();
  });

  it('is in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    const user = userEvent.setup();
    fakeGeolocation(null);
    await renderApp();
    await user.click(await screen.findByLabelText('Van'));
    await user.click(screen.getByRole('option', { name: 'Gebruik mijn locatie' }));
    expect(
      screen.getByText('Dichtstbijzijnde halte: Schiedam, Broersvest, op 10 m.'),
    ).toBeVisible();
    await user.click(
      screen.getByRole('button', {
        name: 'Neem het dichtstbijzijnde treinstation: Schiedam Centrum, op 30 m',
      }),
    );
    expect(screen.getByText('Dichtstbijzijnde station: Schiedam Centrum, op 30 m.')).toBeVisible();
  });

  it('says so when the position is refused, and when it is not available', async () => {
    const user = userEvent.setup();
    fakeGeolocation({ code: ERRORS.PERMISSION_DENIED });
    await renderApp();
    await user.click(await screen.findByLabelText('From'));
    await user.click(screen.getByRole('option', { name: 'Use my location' }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      "Sprinter may not use your location. Allow it in your browser's settings, or type a station.",
    );
    expect(screen.getByLabelText('From')).toHaveValue('');
    fakeGeolocation({ code: ERRORS.POSITION_UNAVAILABLE });
    await user.click(screen.getByLabelText('From'));
    await user.click(screen.getByRole('option', { name: 'Use my location' }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Your location is not available right now. Type a station instead.',
    );
  });

  it('is not offered where the browser has no position at all', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByLabelText('From'));
    expect(screen.queryByRole('option', { name: 'Use my location' })).toBeNull();
  });
});

describe('other names', () => {
  it('finds a station by an alias and shows which', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByLabelText('To'));
    await user.keyboard('den bosch');
    const list = screen.getByRole('listbox', { name: 'Stations for ‘To’' });
    expect(within(list).getAllByRole('option')[0]).toHaveTextContent(
      "'s-Hertogenbosch (Den Bosch) HT",
    );
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText('To')).toHaveValue("'s-Hertogenbosch");
  });
});
