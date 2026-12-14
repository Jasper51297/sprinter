import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { Itinerary, SearchView } from '@sprinter/contracts';
import { matchStations } from '../components/StationPicker.tsx';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { formatClock } from '../domain/time.ts';
import { ApiFailure } from '../engine/http.ts';
import { STATIONS } from '../test/fixtures.ts';
import { freshStore, renderApp, SAMPLE, SAMPLE_NOW, saveSearch } from '../test/helpers.tsx';
import { memoryAccounts, memoryOutcomes } from '../test/server.ts';

describe('station matching', () => {
  it('ranks exact codes, then name prefixes, then word prefixes', () => {
    expect(matchStations(STATIONS, 'ut')[0]?.name).toBe('Utrecht Centraal');
    expect(matchStations(STATIONS, 'rotterdam').map((s) => s.code)).toEqual(['rtb', 'rtd']);
    expect(matchStations(STATIONS, 'centraal')[0]?.name).toBe('Amsterdam Centraal');
    expect(matchStations(STATIONS, '')).toEqual([]);
  });
});

describe('results screen', () => {
  const times = (options: readonly Itinerary[]): string[] =>
    options.map((it) => `${formatClock(it.departure)} → ${formatClock(it.arrival)}`);

  it('lists bets and official options in the order the server sends them (it ranks them)', async () => {
    // Reversed: the opposite of the server's ranking, so any ranking in the app would show.
    const view: SearchView = {
      ...SAMPLE,
      result: {
        ...SAMPLE.result,
        aggressive: [...SAMPLE.result.aggressive].reverse(),
        baseline: [...SAMPLE.result.baseline].reverse(),
      },
    };
    const store = await freshStore();
    await saveSearch(store, view);
    await renderApp({ store, hash: '#/results' });

    const bets = await screen.findByRole('region', { name: 'Sprinter bets' });
    const cards = within(bets).getAllByRole('heading', { level: 4 });
    expect(cards.map((h) => h.textContent?.slice(0, 13))).toEqual(times(view.result.aggressive));
    const official = screen.getByRole('region', { name: 'Official-style options' });
    const rows = within(official).getAllByRole('link');
    expect(rows.map((r) => r.textContent?.slice(0, 13))).toEqual(times(view.result.baseline));
  });
});

describe('profiles screen', () => {
  it('edits and saves a profile on the server; the door-close lead is shown, not editable', async () => {
    const user = userEvent.setup();
    const { accounts, store } = await renderApp({ hash: '#/profiles' });
    expect(await screen.findByRole('heading', { name: 'Profiles' })).toBeInTheDocument();
    expect(await screen.findByText(/Doors close: Train 20 s/)).toBeInTheDocument();
    expect(screen.queryByRole('spinbutton', { name: /Doors close/ })).toBeNull();

    const pace = screen.getByRole('spinbutton', { name: /Pace on the flat/ });
    await user.clear(pace);
    await user.type(pace, '2.1');
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    expect(await screen.findByText('Running saved on your Sprinter server.')).toBeInTheDocument();
    // All four profiles go to the server, in the app's order; nothing is kept on the phone.
    const [written] = accounts.profileWrites;
    expect(written?.map((p) => p.id)).toEqual(['relaxed', 'brisk', 'running', 'sprint']);
    expect(written?.[2]?.flatPaceMps).toBe(2.1);
    expect(await store.get('profiles')).toBeUndefined();
  });

  it('shows the profiles stored on the server, and says when saving fails', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({
      profiles: { brisk: { ...DEFAULT_PROFILES.brisk, flatPaceMps: 2.4, label: 'Commute' } },
      active: 'brisk',
    });
    await renderApp({ hash: '#/profiles', accounts });
    expect(await screen.findByRole('radio', { name: 'Commute' })).toBeChecked();
    expect(screen.getByRole('spinbutton', { name: /Pace on the flat/ })).toHaveValue(2.4);
    accounts.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    await user.click(screen.getByRole('button', { name: 'Save Commute' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Not saved: No connection to your Sprinter server.',
    );
  });

  it('has a whistle switch per profile, off by default, saved with the profile (M11)', async () => {
    const user = userEvent.setup();
    const { accounts } = await renderApp({ hash: '#/profiles' });
    const toggle = await screen.findByRole('checkbox', {
      name: 'Respect the NS whistle (no boarding in the last 20 s before departure)',
    });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/always with a warning/)).toBeInTheDocument();
    await user.click(toggle);
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    expect(await screen.findByText('Running saved on your Sprinter server.')).toBeInTheDocument();
    expect(accounts.profiles.profiles[2]?.respectDoorCloseLead).toBe(true);
    // Another profile keeps its own setting.
    await user.click(screen.getByRole('radio', { name: 'Sprint' }));
    expect(screen.getByRole('checkbox', { name: /Respect the NS whistle/ })).not.toBeChecked();
  });

  it('refuses out-of-range values', async () => {
    const user = userEvent.setup();
    await renderApp({ hash: '#/profiles' });
    const pace = await screen.findByRole('spinbutton', { name: /Pace on the flat/ });
    await user.clear(pace);
    await user.type(pace, '40');
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Pace on the flat must be between');
  });

  it('switches the active profile on the server', async () => {
    const user = userEvent.setup();
    const { accounts } = await renderApp({ hash: '#/profiles' });
    await user.click(await screen.findByRole('radio', { name: 'Sprint' }));
    await user.click(screen.getByRole('button', { name: 'Use Sprint for searches' }));
    await waitFor(() => expect(accounts.profiles.active).toBe('sprint'));
    expect(screen.getByText('Sprint', { selector: 'strong' })).toBeInTheDocument();
  });

  it('a refused switch of the active profile is undone and said', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    await renderApp({ hash: '#/', accounts });
    expect(await screen.findByRole('radio', { name: 'Running' })).toBeChecked();
    await screen.findByText(/Timetable: 3 h old/); // the profiles have arrived too
    accounts.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    await user.click(screen.getByRole('radio', { name: 'Sprint' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Profile not changed: No connection to your Sprinter server.',
    );
    expect(screen.getByRole('radio', { name: 'Running' })).toBeChecked();
  });
});

describe('settings screen', () => {
  it('has no device token entry; it names the account and links to its screens', async () => {
    await renderApp({ hash: '#/settings', accounts: memoryAccounts({ role: 'admin' }) });
    expect(await screen.findByText('Signed in as rider (admin).')).toBeInTheDocument();
    expect(screen.queryByLabelText(/device token/i)).toBeNull();
    expect(screen.getByRole('link', { name: /^Account:/ })).toHaveAttribute('href', '#/account');
    expect(screen.getByRole('link', { name: /^Admin:/ })).toHaveAttribute('href', '#/admin');
    expect(screen.getByRole('link', { name: 'Privacy notice' })).toHaveAttribute(
      'href',
      '#/privacy',
    );
  });

  it('shows no admin link to a user', async () => {
    await renderApp({ hash: '#/settings' });
    expect(await screen.findByText('Signed in as rider.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /^Admin:/ })).toBeNull();
  });

  it("shows the server's data, engine and live status, and the attribution", async () => {
    await renderApp({ hash: '#/settings' });
    const data = await screen.findByRole('region', { name: 'Your Sprinter server' });
    expect(await within(data).findByText('ready')).toBeInTheDocument();
    expect(within(data).getByText(/^built 14 Dec 04:55 \(3 h old\)$/)).toBeInTheDocument();
    expect(within(data).getByText(/^built 7 Dec 07:55 \(7 days old\)$/)).toBeInTheDocument();
    expect(within(data).getByText('loaded')).toBeInTheDocument();
    expect(
      within(data).getByText('Planned times only (live data unavailable)'),
    ).toBeInTheDocument();
    expect(within(data).getByText(/GTFS-NL by OVapi/)).toBeInTheDocument();
    expect(screen.queryByText(/demo/i)).toBeNull();
    expect(screen.getByRole('link', { name: 'OpenStreetMap contributors' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Rijden de Treinen' })).toBeInTheDocument();
  });
});

const RECORD = {
  id: 'r1',
  at: SAMPLE_NOW,
  transfer: {
    complex_id: 'stoparea:17894',
    from_platform_id: '2993768',
    to_platform_id: '2993758',
    inbound_trip_id: '399185453@20261214',
    onward_trip_id: '404002614@20261214',
    service_date: '20261214',
  },
  profile_id: 'brisk',
  predicted: { needed_s: 55, available_s: 120, breakdown: { alight: 12 } },
  outcome: 'room',
  spare_s: 20,
} as const;

function chooseFile(input: HTMLElement, text: string, size?: number): void {
  const file = new File([text], 'x.json', { type: 'application/json' });
  if (size !== undefined) {
    Object.defineProperty(file, 'size', { value: size });
  }
  fireEvent.change(input, { target: { files: [file] } });
}

describe('history import (through the server)', () => {
  it('sends a file as it is, and shows what the server added', async () => {
    const { outcomes } = await renderApp({ hash: '#/history' });
    expect(await screen.findByText(/Nothing logged yet/)).toBeInTheDocument();
    const input = screen.getByLabelText('Import JSON');
    const file = JSON.stringify({
      format_version: 1,
      exported_at: SAMPLE_NOW,
      app_version: '0.1.0',
      records: [RECORD],
    });
    chooseFile(input, file);
    expect(
      await screen.findByText('Imported 1 record(s); 0 were already on your server.'),
    ).toBeInTheDocument();
    expect(outcomes.imports).toEqual([file]);
    expect(await screen.findByText('Room to spare (20 s)')).toBeInTheDocument();
    // Imported records have no display names: the station name comes from the station list.
    expect(screen.getByText(/Rotterdam Centraal: 2993768 → 2993758/)).toBeInTheDocument();
  });

  it("refuses files that are not JSON or too large, and shows the server's refusal", async () => {
    const outcomes = memoryOutcomes();
    await renderApp({ hash: '#/history', outcomes });
    const input = await screen.findByLabelText('Import JSON');
    chooseFile(input, '{nope');
    expect(await screen.findByText('Not imported: the file is not JSON.')).toBeInTheDocument();
    chooseFile(input, '{}', 26 * 1024 * 1024 + 1);
    expect(
      await screen.findByText(
        'Not imported: the file is larger than 26 MiB, the most your server accepts.',
      ),
    ).toBeInTheDocument();
    outcomes.failure = new ApiFailure(
      'invalid',
      'Your Sprinter server refused the request: invalid request (body.records.0.id).',
      422,
      'invalid-request',
    );
    chooseFile(input, JSON.stringify({ sneaky: true }));
    expect(
      await screen.findByText(
        'Not imported: Your Sprinter server refused the request: invalid request (body.records.0.id).',
      ),
    ).toBeInTheDocument();
    expect(outcomes.imports).toEqual([]);
  });

  it('says when the outcome log is full', async () => {
    const outcomes = memoryOutcomes();
    await renderApp({ hash: '#/history', outcomes });
    const input = await screen.findByLabelText('Import JSON');
    outcomes.failure = new ApiFailure(
      'log-full',
      'The outcome log on your server is full (20,000 records).',
      409,
      'outcome-log-full',
    );
    chooseFile(input, '{"records": []}');
    expect(
      await screen.findByText(
        'Not imported: The outcome log on your server is full (20,000 records).',
      ),
    ).toBeInTheDocument();
  });

  it('shows why the list could not be loaded, and tries again', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes([{ record: { ...RECORD }, display: null }]);
    outcomes.failure = new ApiFailure('no-connection', 'No connection to your Sprinter server.');
    await renderApp({ hash: '#/history', outcomes });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No connection to your Sprinter server.',
    );
    outcomes.failure = null;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Room to spare (20 s)')).toBeInTheDocument();
  });

  it('signed out, history is not shown: the sign-in screen is', async () => {
    await renderApp({ hash: '#/history', accounts: memoryAccounts({ signedIn: false }) });
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'History' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Export JSON' })).toBeNull();
  });
});

describe('profiles reset', () => {
  it('reset to defaults refills the form', async () => {
    const user = userEvent.setup();
    await renderApp({ hash: '#/profiles' });
    const pace = await screen.findByRole('spinbutton', { name: /Pace on the flat/ });
    await user.clear(pace);
    await user.type(pace, '2.5');
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    await user.click(screen.getByRole('button', { name: 'Reset to defaults' }));
    await waitFor(() =>
      expect(screen.getByRole('spinbutton', { name: /Pace on the flat/ })).toHaveValue(3.2),
    );
  });
});
