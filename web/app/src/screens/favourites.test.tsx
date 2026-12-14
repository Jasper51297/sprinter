// Favourite journeys (decision D25): stored with the account on the server; one tap searches,
// leaving now; the current pair can be added; the favourites screen renames, reorders and
// removes them, each change sending the whole list; a refused change says why; at most 20.
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { FAVOURITE_LIMITS } from '@sprinter/contracts';
import { ApiFailure } from '../engine/http.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { renderApp, SAMPLE_NOW } from '../test/helpers.tsx';
import { fixtureEngine, memoryAccounts } from '../test/server.ts';
import { validName } from './FavouritesScreen.tsx';

const SDM = 'stoparea:17964';
const UT = 'stoparea:17843';
const RTD = 'stoparea:17894';

describe('the favourites row', () => {
  it('searches a favourite in one tap, leaving now', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    const accounts = memoryAccounts({
      favourites: [
        { fromId: SDM, toId: UT, label: 'Work' },
        { fromId: UT, toId: SDM },
      ],
    });
    await renderApp({ engine, accounts, now: () => SAMPLE_NOW + 42 });
    const row = await screen.findByRole('region', { name: 'Favourites' });
    expect(
      within(row)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['★ Work', '★ Utrecht Centraal → Schiedam Centrum']);
    await user.click(within(row).getByRole('button', { name: /Work/ }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(engine.searches[0]).toMatchObject({ from: SDM, to: UT, departAfter: SAMPLE_NOW + 42 });
  });

  it('shows a favourite whose station is gone, but it cannot be tapped', async () => {
    const accounts = memoryAccounts({ favourites: [{ fromId: SDM, toId: 'stoparea:gone' }] });
    await renderApp({ accounts });
    const button = await screen.findByRole('button', { name: /Schiedam Centrum → stoparea:gone/ });
    expect(button).toBeDisabled();
    expect(screen.getByText('(not in the timetable now)')).toBeInTheDocument();
  });

  it('adds the chosen pair, once', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    await renderApp({ accounts });
    await user.click(await screen.findByLabelText('From'));
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    await user.click(screen.getByRole('button', { name: 'Add to favourites' }));
    expect(await screen.findByText('Added to your favourites.')).toBeInTheDocument();
    expect(accounts.favouriteWrites).toEqual([[{ fromId: SDM, toId: UT, label: null }]]);
    expect(screen.getByText('This journey is one of your favourites.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add to favourites' })).toBeNull();
    expect(screen.getByRole('region', { name: 'Favourites' })).toHaveTextContent(
      'Schiedam Centrum → Utrecht Centraal',
    );
  });

  it('offers no more than the account may keep', async () => {
    const user = userEvent.setup();
    const others = ['a', 'b', 'c', 'd', 'e'].flatMap((x) =>
      ['1', '2', '3', '4'].map((y) => ({ fromId: `stoparea:${x}`, toId: `stoparea:${y}` })),
    );
    expect(others).toHaveLength(FAVOURITE_LIMITS.maxItems);
    await renderApp({ accounts: memoryAccounts({ favourites: others }) });
    await user.click(await screen.findByLabelText('From'));
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    expect(screen.getByRole('button', { name: 'Add to favourites' })).toBeDisabled();
    expect(screen.getByText(/You have 20 favourites, the most an account keeps/)).toBeVisible();
  });
});

describe('the favourites screen', () => {
  it('renames, reorders and removes, sending the whole list each time', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({
      favourites: [
        { fromId: SDM, toId: UT },
        { fromId: UT, toId: RTD, label: 'Home' },
      ],
    });
    await renderApp({ accounts, hash: '#/favourites' });
    expect(await screen.findByRole('heading', { name: 'Favourites' })).toBeInTheDocument();
    const names = await screen.findAllByLabelText('Name (optional)');
    await user.type(names[0] as HTMLElement, 'Work');
    await user.click(screen.getAllByRole('button', { name: 'Save name' })[0] as HTMLElement);
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(accounts.favouriteWrites.at(-1)).toEqual([
      { fromId: SDM, toId: UT, label: 'Work' },
      { fromId: UT, toId: RTD, label: 'Home' },
    ]);
    await user.click(screen.getByRole('button', { name: 'Move Home up' }));
    expect(accounts.favouriteWrites.at(-1)?.map((f) => f.label)).toEqual(['Home', 'Work']);
    await user.click(await screen.findByRole('button', { name: 'Remove Work' }));
    expect(accounts.favouriteWrites.at(-1)).toEqual([{ fromId: UT, toId: RTD, label: 'Home' }]);
    const list = screen.getByRole('list', { name: 'Favourites' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
  });

  it('says why a change was refused and keeps the list', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ favourites: [{ fromId: SDM, toId: UT }] });
    await renderApp({ accounts, hash: '#/favourites' });
    const remove = await screen.findByRole('button', { name: /^Remove/ });
    accounts.failure = new ApiFailure('rate-limited', 'Too many requests: try again in 12 s.');
    await user.click(remove);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Not saved: Too many requests: try again in 12 s.',
    );
    const list = screen.getByRole('list', { name: 'Favourites' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
  });

  it('says why the server refused a name it checks itself', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ favourites: [{ fromId: SDM, toId: UT }] });
    await renderApp({ accounts, hash: '#/favourites' });
    const name = await screen.findByLabelText('Name (optional)');
    // A name the app accepts, which the server (with rules of its own) refuses.
    await user.type(name, 'Werk');
    accounts.failure = new ApiFailure(
      'invalid',
      'Your Sprinter server refused the request: invalid label (favourites).',
      422,
    );
    await user.click(screen.getByRole('button', { name: 'Save name' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Not saved: Your Sprinter server refused the request: invalid label (favourites).',
    );
    expect(accounts.favouriteWrites).toEqual([]);
    expect(name).toHaveValue('Werk');
  });

  it('refuses a name the server would refuse, before sending', async () => {
    expect(validName('')).toBe(true);
    expect(validName('Work')).toBe(true);
    expect(validName(' Work')).toBe(false);
    expect(validName('x'.repeat(41))).toBe(false);
    expect(validName('Wo\u200brk')).toBe(false);
    // Counted in code points, as the server counts them: 40 emoji fit, 41 do not.
    expect(validName('🚆'.repeat(40))).toBe(true);
    expect(validName('🚆'.repeat(41))).toBe(false);
    expect(validName('Home\u{E000}')).toBe(false); // private use
    expect(validName('\u3164')).toBe(false); // an invisible filler
    expect(validName('a\u1160b')).toBe(false); // another filler
    expect(validName('e\u0301\u0301')).toBe(true); // two combining marks
    expect(validName('e\u0301\u0301\u0301')).toBe(false); // three in a row
    expect(validName('Werk 👩\u200d💻')).toBe(false); // a zero-width joiner
    const user = userEvent.setup();
    await renderApp({
      accounts: memoryAccounts({ favourites: [{ fromId: SDM, toId: UT }] }),
      hash: '#/favourites',
    });
    await user.type(await screen.findByLabelText('Name (optional)'), ' Work');
    expect(screen.getByText(/A name has at most 40 characters/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save name' })).toBeDisabled();
  });

  it('is in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    await renderApp({
      accounts: memoryAccounts({ favourites: [{ fromId: SDM, toId: UT }] }),
      hash: '#/favourites',
    });
    expect(await screen.findByRole('heading', { name: 'Favorieten' })).toBeInTheDocument();
    expect(
      await screen.findByRole('button', {
        name: 'Schiedam Centrum → Utrecht Centraal verwijderen',
      }),
    ).toBeInTheDocument();
  });
});

describe('read limits', () => {
  it("says when the favourites hit a read limit, and asks again after the server's wait", async () => {
    const accounts = memoryAccounts({ favourites: [{ fromId: SDM, toId: UT, label: 'Work' }] });
    const load = accounts.account.favourites.bind(accounts.account);
    let calls = 0;
    accounts.account.favourites = () => {
      calls += 1;
      return calls === 1
        ? Promise.reject(
            new ApiFailure(
              'rate-limited',
              'Too many requests: try again in 1 s.',
              429,
              'rate-limited',
              1,
            ),
          )
        : load();
    };
    await renderApp({ accounts });
    expect(
      await screen.findByText('Favourites not loaded: Too many requests: try again in 1 s.'),
    ).toBeVisible();
    const row = await screen.findByRole('region', { name: 'Favourites' }, { timeout: 3000 });
    expect(within(row).getByRole('button', { name: /Work/ })).toBeEnabled();
    expect(calls).toBe(2);
    expect(screen.queryByText(/Favourites not loaded/)).toBeNull();
  });

  it('says when the station list hits a read limit, with Try again', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    const stations = engine.stations.bind(engine);
    let calls = 0;
    engine.stations = () => {
      calls += 1;
      return calls === 1
        ? Promise.reject(
            new ApiFailure(
              'rate-limited',
              'Too many requests: try again in 5 s.',
              429,
              'rate-limited',
              5,
            ),
          )
        : stations();
    };
    await renderApp({ engine });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many requests: try again in 5 s.',
    );
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await user.click(await screen.findByLabelText('From'));
    await user.keyboard('schied');
    expect(await screen.findByRole('option', { name: /Schiedam Centrum/ })).toBeInTheDocument();
  });
});
