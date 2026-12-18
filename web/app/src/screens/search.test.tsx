// The search screen: "Now" searches from the exact time; a day and a time in 5-minute steps,
// starting at the next mark; swapping from and to; recent stations kept per account on the phone
// and removed at sign-out; smart station matching in the field; stops that are not train stations
// labelled with their modes; a note when a search takes a while.
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SLOW_SEARCH_MS } from '../components/SlowSearchNote.tsx';
import { amsterdamToEpoch } from '../domain/time.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { ACCOUNT_ID, freshStore, renderApp, SAMPLE_NOW, searchSample } from '../test/helpers.tsx';
import { SAMPLE_STATUS } from '../test/fixtures.ts';
import { fixtureEngine, memoryAccounts } from '../test/server.ts';

async function pickStations(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('ut');
  await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
}

describe('when to leave', () => {
  it('"Now" is the default and searches from the exact current time', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    const now = SAMPLE_NOW + 77; // 07:56:17, not a 5-minute mark
    await renderApp({ engine, now: () => now });
    expect(await screen.findByRole('radio', { name: 'Now' })).toBeChecked();
    expect(screen.queryByLabelText('Hour')).toBeNull();
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(engine.searches[0]?.departAfter).toBe(now);
  });

  it('a day shows hour and minute in 5-minute steps, from the next mark', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await renderApp({ engine, now: () => amsterdamToEpoch(2026, 12, 14, 7, 52) });
    await user.click(await screen.findByRole('radio', { name: /Today/ }));
    const hour = screen.getByLabelText('Hour');
    const minute = screen.getByLabelText('Minute');
    expect(hour).toHaveValue('7');
    expect(minute).toHaveValue('55');
    expect(
      within(minute)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['00', '05', '10', '15', '20', '25', '30', '35', '40', '45', '50', '55']);
    expect(within(hour).getAllByRole('option')).toHaveLength(24);
    await user.selectOptions(hour, '9');
    await user.selectOptions(minute, '35');
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(engine.searches[0]?.departAfter).toBe(amsterdamToEpoch(2026, 12, 14, 9, 35));
  });

  it('keeps the chosen time when another day is picked', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await renderApp({ engine });
    await user.click(await screen.findByRole('radio', { name: /Today/ }));
    await user.selectOptions(screen.getByLabelText('Hour'), '18');
    await user.selectOptions(screen.getByLabelText('Minute'), '05');
    await user.click(screen.getByRole('radio', { name: /Tomorrow/ }));
    expect(screen.getByLabelText('Hour')).toHaveValue('18');
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(engine.searches[0]?.departAfter).toBe(amsterdamToEpoch(2026, 12, 15, 18, 5));
    // Back to "Now": the selects go, the exact time is used.
    await user.click(screen.getByRole('link', { name: 'Search' }));
    await user.click(await screen.findByRole('radio', { name: 'Now' }));
    expect(screen.queryByLabelText('Hour')).toBeNull();
  });

  it('is in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    await renderApp();
    const group = await screen.findByRole('group', { name: 'Wanneer' });
    expect(within(group).getByRole('radio', { name: 'Nu' })).toBeChecked();
    expect(within(group).getByRole('radio', { name: 'Vandaag, ma 14 dec' })).toBeInTheDocument();
    expect(within(group).getByRole('radio', { name: 'Morgen, di 15 dec' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Zoeken' })).toBeInTheDocument();
  });
});

describe('stations', () => {
  it('swaps from and to', async () => {
    const user = userEvent.setup();
    await renderApp();
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Swap from and to' }));
    expect(screen.getByLabelText('From')).toHaveValue('Utrecht Centraal');
    expect(screen.getByLabelText('To')).toHaveValue('Schiedam Centrum');
  });

  it('finds a station with a typo and says how many match', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByLabelText('From'));
    await user.keyboard('schiedm');
    expect(await screen.findByRole('option', { name: /Schiedam Centrum/ })).toBeInTheDocument();
    expect(screen.getByText(/^\d+ stations? found$/)).toHaveAttribute('role', 'status');
  });

  it('moves through the matches with the arrow keys, keeping focus in the field', async () => {
    const user = userEvent.setup();
    await renderApp();
    const from = await screen.findByRole('combobox', { name: 'From' });
    await user.click(from);
    await user.keyboard('centr');
    const list = screen.getByRole('listbox', { name: 'Stations for ‘From’' });
    const options = within(list).getAllByRole('option');
    expect(options.length).toBeGreaterThan(1);
    expect(from).toHaveAttribute('aria-expanded', 'true');
    await user.keyboard('{ArrowDown}{ArrowDown}');
    expect(from).toHaveFocus();
    expect(from).toHaveAttribute('aria-activedescendant', options[1]?.id);
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    const second = options[1]?.textContent ?? '';
    await user.keyboard('{Enter}');
    expect(from).toHaveValue(second.replace(/ [A-Z]+$/, ''));
    expect(from).toHaveAttribute('aria-expanded', 'false');
  });

  it('shows recent stations in an empty field, kept on the phone for this account', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await renderApp({ store });
    await searchSample(user);
    expect(await store.get('recentStations')).toEqual({
      accountId: ACCOUNT_ID,
      ids: ['stoparea:17964', 'stoparea:17843'],
    });
    await user.click(screen.getByRole('link', { name: 'Search' }));
    await user.clear(await screen.findByLabelText('From'));
    const recent = await screen.findByRole('listbox', { name: 'Recent stations' });
    expect(
      within(recent)
        .getAllByRole('option')
        .map((b) => b.textContent),
    ).toEqual(['Schiedam Centrum SDM', 'Utrecht Centraal UT']);
  });

  it('shows no recent stations of another account', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await store.set('recentStations', { accountId: 'someone-else', ids: ['stoparea:17964'] });
    await renderApp({ store });
    await user.click(await screen.findByLabelText('From'));
    expect(screen.queryByRole('listbox', { name: 'Recent stations' })).toBeNull();
  });

  it('forgets the recent stations whenever the server says nobody is signed in', async () => {
    // A session that ended elsewhere: the app starts signed out, and only its shell can clean up.
    const store = await freshStore();
    await store.set('recentStations', { accountId: ACCOUNT_ID, ids: ['stoparea:17964'] });
    await renderApp({ store, accounts: memoryAccounts({ signedIn: false }) });
    await screen.findByRole('heading', { name: 'Sign in' });
    await waitFor(async () => expect(await store.get('recentStations')).toBeUndefined());
  });

  it('forgets the recent stations at sign-out', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await store.set('recentStations', { accountId: ACCOUNT_ID, ids: ['stoparea:17964'] });
    await renderApp({ store, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByText('Signed out.')).toBeInTheDocument();
    await waitFor(async () => expect(await store.get('recentStations')).toBeUndefined());
  });
});

describe('days and times the timetable or the clock does not have', () => {
  const status = (serviceDates: string[]) => ({
    ...SAMPLE_STATUS,
    timetable: { ...SAMPLE_STATUS.timetable, serviceDates },
  });

  it('shows Today without a timetable, but does not offer it', async () => {
    await renderApp({ engine: fixtureEngine({ status: status(['20261215', '20261216']) }) });
    await screen.findByText('Timetable on your server: Tue 15 Dec – Wed 16 Dec.');
    const today = screen.getByRole('radio', { name: /Today/ });
    expect(today).toBeDisabled();
    expect(today.closest('label')).toHaveTextContent('(no timetable)');
    expect(screen.getByRole('radio', { name: /Tomorrow/ })).toBeEnabled();
  });

  it('checks the timetable before a favourite searches, as a typed search does', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine({ status: status(['20261212', '20261213']) });
    const accounts = memoryAccounts({
      favourites: [{ fromId: 'stoparea:17964', toId: 'stoparea:17843' }],
    });
    await renderApp({ engine, accounts });
    const row = await screen.findByRole('region', { name: 'Favourites' });
    await user.click(within(row).getByRole('button'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The timetable on your server covers Sat 12 Dec – Sun 13 Dec only.',
    );
    expect(engine.searches).toHaveLength(0);
  });

  it('starts a day at the next 5-minute mark of the moment it is tapped', async () => {
    const user = userEvent.setup();
    let now = amsterdamToEpoch(2026, 12, 14, 7, 52);
    await renderApp({ now: () => now });
    await screen.findByRole('radio', { name: 'Now' });
    now = amsterdamToEpoch(2026, 12, 14, 9, 41); // the screen stayed open
    await user.click(screen.getByRole('radio', { name: /Today/ }));
    expect(screen.getByLabelText('Hour')).toHaveValue('9');
    expect(screen.getByLabelText('Minute')).toHaveValue('45');
  });

  it('does not offer the hour the clocks skip in spring', async () => {
    const user = userEvent.setup();
    // Saturday 27 March 2027, 01:00: the clocks go forward tonight at 02:00.
    const engine = fixtureEngine({ status: status(['20270327', '20270328']) });
    await renderApp({ engine, now: () => amsterdamToEpoch(2027, 3, 27, 1, 58) });
    await user.click(await screen.findByRole('radio', { name: /Today/ }));
    expect(screen.getByLabelText('Hour')).toHaveValue('2');
    // Tomorrow has no 02:xx: the hour moves on to 03.
    await user.click(screen.getByRole('radio', { name: /Tomorrow/ }));
    expect(screen.getByLabelText('Hour')).toHaveValue('3');
    const two = within(screen.getByLabelText('Hour')).getByRole('option', { name: '02' });
    expect(two).toBeDisabled();
  });
});

describe('the station field with a screen reader', () => {
  it('keeps the chosen station in the field on focus; typing replaces it', async () => {
    const user = userEvent.setup();
    await renderApp();
    const from = await screen.findByRole('combobox', { name: 'From' });
    await user.click(from);
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.tab();
    await user.tab({ shift: true });
    expect(from).toHaveFocus();
    // Focus does not empty the field: the station is read out.
    expect(from).toHaveValue('Schiedam Centrum');
    await user.keyboard('ut');
    expect(from).toHaveValue('ut');
    expect(await screen.findByRole('option', { name: /Utrecht Centraal/ })).toBeInTheDocument();
  });

  it('has its live region in place before the first count, so that count is read out', async () => {
    const user = userEvent.setup();
    await renderApp();
    const from = await screen.findByRole('combobox', { name: 'From' });
    const region = document.getElementById(`${from.id}-count`);
    expect(region).not.toBeNull();
    expect(region).toHaveAttribute('role', 'status');
    expect(region).toHaveTextContent('');
    await user.click(from);
    await user.keyboard('ut');
    expect(region).toHaveTextContent(/stations? found/);
  });
});

describe('stops that are not train stations', () => {
  it('labels a stop with its modes and lists train stations first on an equal match', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByLabelText('From'));
    // By name the bus stop comes first; the train station leads all the same.
    await user.keyboard('schiedam');
    const list = screen.getByRole('listbox', { name: 'Stations for ‘From’' });
    const shown = () =>
      within(list)
        .getAllByRole('option')
        .map((o) => o.textContent);
    expect(shown()).toEqual(['Schiedam Centrum SDM', 'Schiedam, Broersvest Bus']);
    await user.clear(screen.getByLabelText('From'));
    await user.keyboard('leidseplein');
    expect(shown()).toEqual(['Amsterdam, Leidseplein Tram · Bus']);
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText('From')).toHaveValue('Amsterdam, Leidseplein');
  });

  it('labels them in Dutch with a Dutch phone', async () => {
    setLanguageChoice('nl');
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByLabelText('Van'));
    await user.keyboard('leidseplein');
    expect(screen.getByRole('option', { name: /Leidseplein/ })).toHaveTextContent(
      'Amsterdam, Leidseplein Tram · Bus',
    );
  });
});

describe('a search that takes a while', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('says after a moment that searching with buses can take a few seconds', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const engine = fixtureEngine();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const search = engine.search.bind(engine);
    engine.search = async (request) => {
      await gate;
      return search(request);
    };
    await renderApp({ engine });
    await pickStations(user);
    const note = 'Searching with buses can take a few seconds.';
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeDisabled();
    await act(() => vi.advanceTimersByTimeAsync(SLOW_SEARCH_MS - 200));
    expect(screen.queryByText(note)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.getByText(note)).toHaveAttribute('role', 'status');
    release();
    await screen.findByRole('heading', { name: 'Sprinter bets' });
    expect(screen.queryByText(note)).toBeNull();
  });
});
