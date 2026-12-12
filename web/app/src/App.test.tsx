import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES } from './domain/profiles.ts';
import { ApiFailure } from './engine/http.ts';
import { freshStore, renderApp, SAMPLE_NOW, searchSample } from './test/helpers.tsx';
import { fixtureEngine, memoryOutcomes, sampleFor } from './test/server.ts';

type User = ReturnType<typeof userEvent.setup>;

async function openFirstBetTransfer(user: User): Promise<void> {
  const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
  await user.click(within(bets).getAllByRole('link')[0]!);
  await user.click(await screen.findByRole('link', { name: 'Transfer details' }));
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('search → results → transfer → outcome, on the server', () => {
  it('sends the search with the profile and shows official options apart from bets', async () => {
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
        profile: DEFAULT_PROFILES.running,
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
    // Every bet carries the label; ranked by expected saving (M3).
    for (const card of cards) {
      expect(within(card).getByText('Sprinter estimate — not NS information')).toBeInTheDocument();
    }
    expect(within(cards[0]!).getByText('08:59 → 09:42')).toBeInTheDocument();
    expect(within(cards[0]!).getByText('Saves 15 min if you make it')).toBeInTheDocument();
    expect(within(cards[0]!).getByText(/^Free bet/)).toBeInTheDocument();
    expect(within(cards[0]!).getByText('79 % chance (medium)')).toBeInTheDocument();
    expect(within(cards[0]!).getByText('61 s (1–2 min)')).toBeInTheDocument();
    expect(within(cards[1]!).getByText('64 % chance (low)')).toBeInTheDocument();
    expect(within(cards[3]!).getByText('34 % chance (low)')).toBeInTheDocument();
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
      'Along the platforms (best door)',
      'Walking/running',
      'Stairs, escalators, lifts',
      'Ticket gates (train ↔ metro)',
      'Doors close before departure',
      'Your reserve',
      'Learned correction',
    ]) {
      expect(
        within(table).getByRole('rowheader', { name: new RegExp(row.replace(/[()]/g, '.')) }),
      ).toBeInTheDocument();
    }
    expect(within(table).getByRole('row', { name: /Total you need 59 s/ })).toBeInTheDocument();
    expect(screen.getByText(/does not respect the whistle/)).toBeInTheDocument();
    expect(screen.getByText('From OpenStreetMap.')).toBeInTheDocument();
    expect(screen.getByText(/stairs down \(30 steps\)/)).toBeInTheDocument();
    expect(screen.getByText(/assumes you are at the best door/)).toBeInTheDocument();
    expect(screen.getByText('1.1 m/s (3.8 km/h)')).toBeInTheDocument();
    expect(screen.getByText('3 min')).toBeInTheDocument(); // NS change time at Rotterdam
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
      inbound: 'Sprinter 5019',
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
    expect(await screen.findByText('Exported 1 record(s).')).toBeInTheDocument();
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

  it("sends the profile's confidence floor; the server leaves out the bets below it", async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await store.set('profiles', { running: { ...DEFAULT_PROFILES.running, confidenceFloor: 0.6 } });
    // As the server answers with that floor: the two bets with a known chance below 60 % left out.
    const engine = fixtureEngine({
      view: (request) => {
        const view = sampleFor(request);
        const aggressive = view.result.aggressive.filter((it) => (it.bet?.pMake ?? 1) >= 0.6);
        return { ...view, result: { ...view.result, aggressive } };
      },
    });
    await renderApp({ store, engine });
    await searchSample(user);
    expect(engine.searches[0]?.profile.confidenceFloor).toBe(0.6);
    const bets = screen.getByRole('region', { name: 'Sprinter bets' });
    expect(within(bets).getAllByRole('article')).toHaveLength(2);
    expect(within(bets).queryByText(/hidden/)).toBeNull();
  });
});

describe('the server connection', () => {
  it('without a device token: no demo, a prompt for the token, and nothing asked', async () => {
    const user = userEvent.setup();
    const { engine } = await renderApp({ token: null });
    expect(
      await screen.findByRole('heading', { name: 'Connect to your Sprinter server' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('connection')).toHaveTextContent(
      'Not connected: enter your device token in Settings.',
    );
    expect(screen.queryByText(/demo/i)).toBeNull();
    expect(screen.queryByLabelText('From')).toBeNull();
    expect(engine.statusCalls).toBe(0);

    // A token entered in Settings takes effect at once: no reload.
    await user.click(screen.getByRole('link', { name: 'Enter device token' }));
    await user.type(
      await screen.findByLabelText('Device token', { selector: 'input' }),
      'abcdefghijklmnopqrstuvwxyz012345',
    );
    await user.click(screen.getByRole('button', { name: 'Save token' }));
    await waitFor(() => expect(engine.statusCalls).toBe(1));
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Search' }));
    await searchSample(user);
    expect(engine.searches).toHaveLength(1);
  });

  it('shows why the server could not be asked, and tries again on request', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    engine.failure = new ApiFailure('refused', 'Device token refused: check it in Settings.', 401);
    await renderApp({ engine });
    expect(await screen.findByTestId('connection')).toHaveTextContent(
      'Device token refused: check it in Settings.',
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Device token refused');
    engine.failure = null;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('after a refused token it never asks again by itself, only on "Try again"', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    engine.failure = new ApiFailure('refused', 'Device token refused: check it in Settings.', 401);
    await renderApp({ engine });
    expect(await screen.findByTestId('connection')).toHaveTextContent('Device token refused');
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
    await user.click(await screen.findByRole('button', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('button', { name: /Utrecht Centraal/ }));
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
