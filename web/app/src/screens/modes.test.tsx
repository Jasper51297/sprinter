// Choosing the modes of transport (decision D34): Settings lists the timetable's modes, all on
// until the account turns one off, at least one stays on; the choice is stored with the account;
// every search sends the modes chosen; the station picker offers only stations they serve.
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { renderApp, searchSample } from '../test/helpers.tsx';
import { memoryAccounts } from '../test/server.ts';

const modes = () => screen.getByRole('group', { name: 'Modes of transport' });

describe('the modes of transport', () => {
  it('lists the timetable modes, all on, and stores a mode turned off with the account', async () => {
    const user = userEvent.setup();
    const { accounts } = await renderApp({ hash: '#/settings' });
    await screen.findByRole('heading', { name: 'Modes of transport' });
    const boxes = within(modes()).getAllByRole('checkbox');
    expect(boxes.map((b) => b.closest('label')?.textContent)).toEqual([
      'Train',
      'Metro',
      'Tram',
      'Bus',
    ]);
    expect(boxes.every((b) => (b as HTMLInputElement).checked)).toBe(true);
    await user.click(within(modes()).getByRole('checkbox', { name: 'Bus' }));
    await waitFor(() => expect(accounts.settingsWrites).toEqual([{ excludedModes: ['bus'] }]));
    expect(within(modes()).getByRole('checkbox', { name: 'Bus' })).not.toBeChecked();
    expect(accounts.settings.excludedModes).toEqual(['bus']);
    await user.click(within(modes()).getByRole('checkbox', { name: 'Bus' }));
    await waitFor(() => expect(accounts.settings.excludedModes).toEqual([]));
  });

  it('keeps at least one mode on', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ excludedModes: ['bus', 'metro'] });
    await renderApp({ accounts, hash: '#/settings' });
    await screen.findByRole('heading', { name: 'Modes of transport' });
    await user.click(within(modes()).getByRole('checkbox', { name: 'Tram' }));
    await waitFor(() => expect(accounts.settings.excludedModes).toEqual(['bus', 'metro', 'tram']));
    expect(within(modes()).getByRole('checkbox', { name: 'Train' })).toBeDisabled();
    expect(screen.getByText('At least one mode stays on.')).toBeInTheDocument();
  });

  it('says when the choice could not be stored, and keeps what was', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.account.saveSettings = () => Promise.reject(new Error('no connection'));
    await renderApp({ accounts, hash: '#/settings' });
    await screen.findByRole('heading', { name: 'Modes of transport' });
    await user.click(within(modes()).getByRole('checkbox', { name: 'Metro' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Not changed:/);
    expect(within(modes()).getByRole('checkbox', { name: 'Metro' })).toBeChecked();
  });

  it('every search sends the modes chosen; the picker offers only stations they serve', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ excludedModes: ['bus', 'tram'] });
    const { engine } = await renderApp({ accounts });
    // "Schiedam, Broersvest" is a bus stop: with buses off it is not offered.
    await user.click(await screen.findByLabelText('From'));
    await user.keyboard('schiedam');
    const listed = await screen.findAllByRole('option');
    expect(listed.map((o) => o.textContent)).not.toContain('Schiedam, Broersvest');
    expect(listed.some((o) => o.textContent?.startsWith('Schiedam Centrum'))).toBe(true);
    await user.clear(screen.getByLabelText('From'));
    await searchSample(user);
    expect(engine.searches[0]?.modes).toEqual(['metro', 'rail']);
  });

  it('is in Dutch', async () => {
    setLanguageChoice('nl');
    await renderApp({ hash: '#/settings' });
    await screen.findByRole('heading', { name: 'Vervoerswijzen' });
    const group = screen.getByRole('group', { name: 'Vervoerswijzen' });
    expect(
      within(group)
        .getAllByRole('checkbox')
        .map((b) => b.closest('label')?.textContent),
    ).toEqual(['Trein', 'Metro', 'Tram', 'Bus']);
  });
});
