import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES } from './domain/profiles.ts';
import { ApiFailure } from './engine/http.ts';
import { BEST_BET, renderApp, SAMPLE_NOW, searchSample } from './test/helpers.tsx';
import { fixtureEngine, memoryAccounts, memoryOutcomes, sampleFor } from './test/server.ts';

type User = ReturnType<typeof userEvent.setup>;

/** Opens the transfer of the sample's best bet (`BEST_BET`). */
async function openFirstBetTransfer(user: User): Promise<void> {
  const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
  await user.click(within(bets).getAllByRole('link')[BEST_BET]!);
  await user.click(await screen.findByRole('link', { name: 'Transfer details' }));
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('search → results → transfer → outcome, on the server', () => {
  it('sends the search with the profile id and shows official options apart from bets', async () => {
    const user = userEvent.setup();
    const { engine } = await renderApp();
    expect(await screen.findByRole('radio', { name: 'Running' })).toBeChecked(); // default (M10)
    await searchSample(user);

    expect(engine.searches).toEqual([
      {
        from: 'stoparea:17964',
        to: 'stoparea:17843',
        departAfter: SAMPLE_NOW,
        windowS: 3600,
        maxTransfers: 3,
        profileId: 'running',
        // Decision D34: every search names the modes chosen (all of the timetable's here).
        modes: ['bus', 'metro', 'rail', 'tram'],
      },
    ]);
    expect(
      screen.getByRole('heading', { name: 'Schiedam Centrum → Utrecht Centraal' }),
    ).toBeInTheDocument();

    const official = screen.getByRole('region', { name: 'Official-style options' });
    const rows = within(official).getAllByRole('link');
    expect(rows).toHaveLength(11);
    expect(rows[0]).toHaveTextContent('08:08 → 09:28');
    expect(within(official).queryByText(/Sprinter estimate/)).toBeNull();

    const bets = screen.getByRole('region', { name: 'Sprinter bets' });
    const cards = within(bets).getAllByRole('article');
    expect(cards).toHaveLength(4);
    // The bets come first, then the official-style options (decision M17).
    expect(bets.compareDocumentPosition(official) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(
      cards.map((c) =>
        within(c)
          .getByText(/^\d\d:\d\d → /)
          .textContent?.slice(0, 13),
      ),
    ).toEqual(['08:14 → 08:57', '08:30 → 09:12', '08:44 → 09:27', '08:59 → 09:42']);
    // Every bet carries the label; in departure order (M17).
    for (const card of cards) {
      expect(within(card).getByText('Sprinter estimate — not NS information')).toBeInTheDocument();
    }
    expect(within(cards[BEST_BET]!).getByText('08:59 → 09:42')).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('Saves 15 min if you make it')).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText(/^Free bet/)).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('79 % chance (medium)')).toBeInTheDocument();
    expect(within(cards[BEST_BET]!).getByText('61 s (1–2 min)')).toBeInTheDocument();
    expect(within(cards[0]!).getByText('64 % chance (low)')).toBeInTheDocument();
    expect(within(cards[1]!).getByText('34 % chance (low)')).toBeInTheDocument();
  });

  it('opens the transfer detail with the breakdown, the path and the official change time', async () => {
    const user = userEvent.setup();
    await renderApp();
    await searchSample(user);
    await openFirstBetTransfer(user);

    expect(
      await screen.findByRole('heading', { name: 'Change at Rotterdam Centraal' }),
    ).toBeVisible();
    expect(screen.getByText('platform 6 → platform 14')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Safety warning' })).toBeNull();

    const table = screen.getByRole('table');
    for (const row of [
      'Getting off the train',
      'Along the platforms',
      'Walking/running',
      'Stairs, escalators, lifts',
      'Checking out and in',
      'Doors close before departure',
      'Your reserve',
      'Learned correction',
    ]) {
      expect(
        within(table).getByRole('rowheader', { name: new RegExp(row.replace(/[()]/g, '.')) }),
      ).toBeInTheDocument();
    }
    expect(within(table).getByRole('row', { name: /Total you need 59 s/ })).toBeInTheDocument();
    expect(
      within(table).getByRole('rowheader', { name: /Along the platforms.*best door/ }),
    ).toBeInTheDocument();
    expect(screen.getByText(/does not respect the whistle/)).toBeInTheDocument();
    expect(screen.getByText('From OpenStreetMap.')).toBeInTheDocument();
    expect(screen.getByText(/stairs down \(30 steps\)/)).toBeInTheDocument();
    expect(screen.getByText(/assumes you are at the best door/)).toBeInTheDocument();
    expect(screen.getByText('1.1 m/s (3.8 km/h)')).toBeInTheDocument();
    expect(screen.getByText('5 min')).toBeInTheDocument(); // NS change time at Rotterdam (IFF)
  });

  it('logs an outcome on the server in two taps, adds seconds, and shows it in history', async () => {
    const user = userEvent.setup();
    const { outcomes } = await renderApp();
    await searchSample(user);
    await openFirstBetTransfer(user);

    await user.click(await screen.findByRole('button', { name: 'Log outcome' })); // tap 1
    await user.click(screen.getByRole('button', { name: 'Just made it' })); // tap 2
    expect(await screen.findByText('Logged: Just made it.')).toBeInTheDocument();
    const [stored] = [...outcomes.items.values()];
    expect(stored?.record).toMatchObject({
      at: SAMPLE_NOW,
      transfer: {
        complex_id: 'stoparea:17894',
        from_platform_id: '2993768',
        to_platform_id: '2993758',
        inbound_trip_id: '399185453@20261214',
        onward_trip_id: '404002614@20261214',
        service_date: '20261214',
      },
      profile_id: 'running',
      outcome: 'just',
      spare_s: null,
    });
    expect(stored?.display).toEqual({
      station: 'Rotterdam Centraal',
      fromPlatform: 'platform 6',
      toPlatform: 'platform 14',
      inbound: 'S51 5019',
      onward: 'Intercity 28531',
    });

    await user.type(screen.getByLabelText('Seconds to spare? (optional)'), '4');
    await user.click(screen.getByRole('button', { name: 'Save seconds' }));
    expect(await screen.findByText('Saved: 4 s.')).toBeInTheDocument();
    expect([...outcomes.items.values()][0]?.record.spare_s).toBe(4);

    await user.click(screen.getByRole('link', { name: 'History' }));
    expect(await screen.findByText('Just made it (4 s)')).toBeInTheDocument();
    expect(screen.getByText(/Rotterdam Centraal: platform 6 → platform 14/)).toBeInTheDocument();
    expect(
      screen.getByText('Your logged transfers, stored on your Sprinter server.'),
    ).toBeVisible();

    const created: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => {
      created.push(b);
      return 'blob:test';
    });
    URL.revokeObjectURL = vi.fn();
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    await user.click(screen.getByRole('button', { name: 'Export JSON' }));
    expect(await screen.findByText('Exported 1 record.')).toBeInTheDocument();
    expect(click).toHaveBeenCalled();
    const exported = JSON.parse(await created[0]!.text());
    expect(exported.format_version).toBe(1);
    expect(exported.records[0].outcome).toBe('just');
    expect(exported.records[0].spare_s).toBe(4);
  });

  it('undo removes a logged outcome from the server', async () => {
    const user = userEvent.setup();
    const { outcomes } = await renderApp();
    await searchSample(user);
    await openFirstBetTransfer(user);
    await user.click(await screen.findByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Missed it' }));
    expect(
      await screen.findByLabelText('Missed by how many seconds? (optional)'),
    ).toBeInTheDocument();
    expect(outcomes.items.size).toBe(1);
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Outcome removed.')).toBeInTheDocument();
    expect(outcomes.items.size).toBe(0);
  });

  it('says why an outcome was not logged, and keeps the choice open for another try', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes();
    await renderApp({ outcomes });
    await searchSample(user);
    await openFirstBetTransfer(user);
    outcomes.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    await user.click(await screen.findByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Room to spare' }));
    expect(
      await screen.findByText('Not logged: No connection to your Sprinter server.'),
    ).toBeInTheDocument();
    outcomes.failure = null;
    await user.click(screen.getByRole('button', { name: 'Room to spare' }));
    expect(await screen.findByText('Logged: Room to spare.')).toBeInTheDocument();
    expect(outcomes.items.size).toBe(1);
  });

  it('a seconds update for an outcome the server no longer has says so (404)', async () => {
    const user = userEvent.setup();
    const { outcomes } = await renderApp();
    await searchSample(user);
    await openFirstBetTransfer(user);
    await user.click(await screen.findByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Just made it' }));
    await screen.findByText('Logged: Just made it.');
    outcomes.items.clear(); // deleted elsewhere, e.g. on another phone
    await user.type(screen.getByLabelText('Seconds to spare? (optional)'), '9');
    await user.click(screen.getByRole('button', { name: 'Save seconds' }));
    expect(
      await screen.findByText(
        'Seconds not saved: This outcome is no longer on your Sprinter server.',
      ),
    ).toBeInTheDocument();
    // Undo of an outcome that is already gone still ends removed.
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Outcome removed.')).toBeInTheDocument();
  });

  it('refuses a search without two different stations', async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(await screen.findByRole('button', { name: 'Search' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Choose both stations.');
  });

  it("plans with the account's stored profile; the server leaves out the bets below its floor", async () => {
    const user = userEvent.setup();
    const running = { ...DEFAULT_PROFILES.running, confidenceFloor: 0.6 };
    const accounts = memoryAccounts({ profiles: { running } });
    // As the server answers with that floor: the two bets with a known chance below 60 % left out.
    const engine = fixtureEngine({
      view: (request) => {
        const view = sampleFor(request, undefined, { ...DEFAULT_PROFILES, running });
        const aggressive = view.result.aggressive.filter((it) => (it.bet?.pMake ?? 1) >= 0.6);
        return { ...view, result: { ...view.result, aggressive } };
      },
    });
    await renderApp({ accounts, engine });
    await searchSample(user);
    expect(engine.searches[0]?.profileId).toBe('running');
    const bets = screen.getByRole('region', { name: 'Sprinter bets' });
    expect(within(bets).getAllByRole('article')).toHaveLength(2);
    expect(within(bets).queryByText(/hidden/)).toBeNull();
  });
});

describe('the server connection', () => {
  it('signed out: the sign-in screen, no demo, and nothing asked but the auth state', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    const { engine } = await renderApp({ accounts });
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.queryByText(/demo/i)).toBeNull();
    expect(screen.queryByLabelText('From')).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'Main' })).toBeNull();
    expect(engine.statusCalls).toBe(0);
    expect(accounts.calls).toEqual(['state']);

    // Sign-in with a passkey takes effect at once: no reload.
    await user.click(screen.getByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
    await searchSample(user);
    expect(engine.searches).toHaveLength(1);
  });

  it('shows why the server could not be asked, and tries again on request', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    engine.failure = new ApiFailure(
      'locked-out',
      'Too many failed attempts: try again in 15 min.',
      429,
      'too-many-attempts',
    );
    await renderApp({ engine });
    expect(await screen.findByTestId('connection')).toHaveTextContent(
      'Too many failed attempts: try again in 15 min.',
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Too many failed attempts');
    engine.failure = null;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('after a lockout it never asks again by itself, only on "Try again"', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    engine.failure = new ApiFailure(
      'locked-out',
      'Too many failed attempts: try again in 15 min.',
      429,
      'too-many-attempts',
    );
    await renderApp({ engine });
    expect(await screen.findByTestId('connection')).toHaveTextContent('Too many failed attempts');
    expect(engine.statusCalls).toBe(1);
    for (let i = 0; i < 6; i += 1) {
      act(() => {
        window.dispatchEvent(new Event('online')); // a flaky connection
      });
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(engine.statusCalls).toBe(1);
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(engine.statusCalls).toBe(2));
  });

  it('after a lost connection it asks again when the phone is back online', async () => {
    const engine = fixtureEngine();
    engine.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    await renderApp({ engine });
    expect(await screen.findByTestId('connection')).toHaveTextContent('No connection');
    engine.failure = null;
    act(() => {
      window.dispatchEvent(new Event('online'));
    });
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
    expect(engine.statusCalls).toBe(2);
  });

  it('a failed search shows the server error in plain words', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await renderApp({ engine });
    await screen.findByText(/Timetable: 3 h old/);
    engine.failure = new ApiFailure(
      'unavailable',
      'Your Sprinter server is busy with other searches. Try again in a moment.',
      503,
      'busy',
    );
    await user.click(screen.getByLabelText('From'));
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your Sprinter server is busy with other searches. Try again in a moment.',
    );
  });

  it('says when the phone is offline', async () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    await renderApp();
    expect(await screen.findByTestId('connection')).toHaveTextContent(
      'Offline: Sprinter needs a connection to your server.',
    );
  });

  it('shows the server data ages and live status in the header', async () => {
    await renderApp();
    expect(await screen.findByText(/Timetable: 3 h old/)).toHaveTextContent(
      'Timetable: 3 h old · Delays: 7 days old · Station maps: loaded',
    );
    expect(screen.getByTestId('live-status')).toHaveTextContent(
      'Planned times only (live data unavailable)',
    );
  });
});
