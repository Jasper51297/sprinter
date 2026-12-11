import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { matchStations } from '../components/StationPicker.tsx';
import { createFakeEngine } from '../engine/fake-engine.ts';
import { renderApp, T0 } from '../test/helpers.tsx';

describe('station matching', () => {
  it('ranks exact codes, then name prefixes, then word prefixes', async () => {
    const stations = await createFakeEngine(T0).stations();
    expect(matchStations(stations, 'ut')[0]?.name).toBe('Utrecht Centraal');
    expect(matchStations(stations, 'rotterdam').map((s) => s.code)).toEqual(['rtb', 'rtd']);
    expect(matchStations(stations, 'centraal')[0]?.name).toBe('Amsterdam Centraal');
    expect(matchStations(stations, '')).toEqual([]);
  });
});

describe('profiles screen', () => {
  it('edits and saves a profile; the operator door-close lead is shown, not editable', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp({ hash: '#/profiles' });
    expect(await screen.findByRole('heading', { name: 'Profiles' })).toBeInTheDocument();
    expect(screen.getByText(/Doors close: Train 20 s/)).toBeInTheDocument();
    expect(screen.queryByRole('spinbutton', { name: /Doors close/ })).toBeNull();

    const pace = screen.getByRole('spinbutton', { name: /Pace on the flat/ });
    await user.clear(pace);
    await user.type(pace, '2.1');
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    expect(await screen.findByText('Running saved on this phone.')).toBeInTheDocument();
    const saved = (await store.get('profiles')) as Record<string, { flatPaceMps: number }>;
    expect(saved['running']?.flatPaceMps).toBe(2.1);
  });

  it('has a whistle switch per profile, off by default, saved with the profile (M11)', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp({ hash: '#/profiles' });
    const toggle = await screen.findByRole('checkbox', {
      name: 'Respect the NS whistle (no boarding in the last 20 s before departure)',
    });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/always with a warning/)).toBeInTheDocument();
    await user.click(toggle);
    await user.click(screen.getByRole('button', { name: 'Save Running' }));
    expect(await screen.findByText('Running saved on this phone.')).toBeInTheDocument();
    const saved = (await store.get('profiles')) as Record<
      string,
      { respectDoorCloseLead: boolean }
    >;
    expect(saved['running']?.respectDoorCloseLead).toBe(true);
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

  it('switches the active profile', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp({ hash: '#/profiles' });
    await user.click(await screen.findByRole('radio', { name: 'Sprint' }));
    await user.click(screen.getByRole('button', { name: 'Use Sprint for searches' }));
    await waitFor(async () => expect(await store.get('activeProfile')).toBe('sprint'));
  });
});

describe('settings screen', () => {
  it('stores the device token on the phone and never shows it again', async () => {
    const user = userEvent.setup();
    const { store } = await renderApp({ hash: '#/settings' });
    expect(await screen.findByText('No token saved.')).toBeInTheDocument();
    const input = screen.getByLabelText('Device token', { selector: 'input' });
    expect(input).toHaveAttribute('type', 'password');
    await user.type(input, 'short');
    await user.click(screen.getByRole('button', { name: 'Save token' }));
    expect(screen.getByText(/does not look like a device token/)).toBeInTheDocument();
    await user.clear(input);
    await user.type(input, 'abcdefghijklmnopqrstuvwxyz012345');
    await user.click(screen.getByRole('button', { name: 'Save token' }));
    expect(await screen.findByText('A device token is saved.')).toBeInTheDocument();
    expect(await store.get('deviceToken')).toBe('abcdefghijklmnopqrstuvwxyz012345');
    expect(document.body.textContent).not.toContain('abcdefghijklmnopqrstuvwxyz012345');
    expect(screen.getByLabelText('Replace device token')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Remove token' }));
    await waitFor(async () => expect(await store.get('deviceToken')).toBeUndefined());
  });

  it('shows data status and attribution', async () => {
    await renderApp({ hash: '#/settings' });
    const data = await screen.findByRole('region', { name: 'Data on this phone' });
    expect(within(data).getByText(/the real engine is not connected yet/)).toBeInTheDocument();
    expect(screen.getByText(/GTFS-NL by OVapi/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'OpenStreetMap contributors' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Rijden de Treinen' })).toBeInTheDocument();
  });
});

describe('history import', () => {
  it('imports a valid export and refuses a broken one', async () => {
    const { store } = await renderApp({ hash: '#/history' });
    expect(await screen.findByText(/Nothing logged yet/)).toBeInTheDocument();
    const input = screen.getByLabelText('Import JSON');
    const valid = {
      format_version: 1,
      exported_at: T0,
      app_version: '0.1.0',
      records: [
        {
          id: 'r1',
          at: T0,
          transfer: {
            complex_id: 'stoparea:ut',
            from_platform_id: 'ut-18',
            to_platform_id: 'ut-19',
            inbound_trip_id: 'IC 2811@20261211',
            onward_trip_id: 'IC 3511@20261211',
            service_date: '20261211',
          },
          profile_id: 'brisk',
          predicted: { needed_s: 55, available_s: 120, breakdown: { alight: 12 } },
          outcome: 'room',
          spare_s: 20,
        },
      ],
    };
    fireEvent.change(input, {
      target: {
        files: [new File([JSON.stringify(valid)], 'x.json', { type: 'application/json' })],
      },
    });
    expect(
      await screen.findByText('Imported 1 record(s); 0 were already here.'),
    ).toBeInTheDocument();
    expect(await store.listOutcomes()).toHaveLength(1);
    expect(await screen.findByText('Room to spare (20 s)')).toBeInTheDocument();

    fireEvent.change(input, { target: { files: [new File(['{nope'], 'y.json')] } });
    expect(await screen.findByText('Not imported: the file is not JSON.')).toBeInTheDocument();
    fireEvent.change(input, {
      target: { files: [new File([JSON.stringify({ ...valid, sneaky: true })], 'z.json')] },
    });
    expect(
      await screen.findByText(/Not imported: file: unknown field 'sneaky'/),
    ).toBeInTheDocument();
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
