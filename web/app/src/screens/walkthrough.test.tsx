// The first-run walkthrough: shown once to an account that has not seen it, in three steps
// (a bet, live mode, the profile), skippable on every step and with Escape, stored as seen on
// the server when done or skipped, never shown to an account that saw it, translated, and
// opened again from Settings.
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { BEST_BET, renderApp } from '../test/helpers.tsx';
import { memoryAccounts } from '../test/server.ts';

describe('the first-run walkthrough', () => {
  it('walks through three steps once, and Done stores that it was seen', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: false });
    await renderApp({ accounts });
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to Sprinter' });
    expect(within(dialog).getByText('Step 1 of 3')).toBeInTheDocument();
    expect(within(dialog).getByRole('heading', { name: 'A bet, not a promise' })).toBeVisible();
    expect(dialog).toHaveTextContent('not NS information');
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Next' })).toHaveFocus());
    expect(within(dialog).queryByRole('button', { name: 'Back' })).toBeNull();

    await user.click(within(dialog).getByRole('button', { name: 'Next' }));
    expect(within(dialog).getByText('Step 2 of 3')).toBeInTheDocument();
    const live = within(dialog).getByRole('heading', { name: 'Live mode at the change' });
    await waitFor(() => expect(live).toHaveFocus());
    expect(dialog).toHaveTextContent('GO when you have time, TIGHT when it is close, NO-GO');

    await user.click(within(dialog).getByRole('button', { name: 'Next' }));
    expect(within(dialog).getByText('Step 3 of 3')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Back' }));
    expect(within(dialog).getByText('Step 2 of 3')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Next' }));
    expect(accounts.settingsWrites).toEqual([]);

    await user.click(within(dialog).getByRole('button', { name: 'Done' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.settingsWrites).toEqual([{ onboarded: true }]);

    // Not again in this visit: other screens and back.
    await user.click(screen.getByRole('link', { name: 'History' }));
    await user.click(screen.getByRole('link', { name: 'Search' }));
    await screen.findByRole('heading', { name: 'Plan a journey' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.calls.filter((c) => c === 'settings')).toHaveLength(1);
  });

  it('Skip on the first step stores that it was seen too', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: false });
    await renderApp({ accounts });
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to Sprinter' });
    await user.click(within(dialog).getByRole('button', { name: 'Skip' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.settingsWrites).toEqual([{ onboarded: true }]);
  });

  it('keeps focus inside, and Escape skips it', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: false });
    await renderApp({ accounts });
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to Sprinter' });
    const skip = within(dialog).getByRole('button', { name: 'Skip' });
    const next = within(dialog).getByRole('button', { name: 'Next' });
    await waitFor(() => expect(next).toHaveFocus());
    await user.tab();
    expect(skip).toHaveFocus();
    await user.tab({ shift: true });
    expect(next).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.settingsWrites).toEqual([{ onboarded: true }]);
  });

  it('is not shown to an account that has seen it', async () => {
    const accounts = memoryAccounts({ onboarded: true });
    await renderApp({ accounts });
    await screen.findByRole('heading', { name: 'Plan a journey' });
    await waitFor(() => expect(accounts.calls).toContain('settings'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('closes when storing fails, and the app goes on', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: false });
    const account = accounts.account;
    account.saveSettings = () => Promise.reject(new Error('no connection'));
    await renderApp({ accounts });
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to Sprinter' });
    await user.click(within(dialog).getByRole('button', { name: 'Skip' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Plan a journey' })).toBeVisible();
  });

  it('is not shown in live mode', async () => {
    const accounts = memoryAccounts({ onboarded: false });
    await renderApp({ accounts, hash: `#/bet/${BEST_BET}/live/1` });
    await waitFor(() => expect(accounts.calls).toContain('settings'));
    expect(screen.queryByRole('dialog', { name: 'Welcome to Sprinter' })).toBeNull();
  });

  it('the profile step changes the active profile', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: false });
    await renderApp({ accounts });
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to Sprinter' });
    await user.click(within(dialog).getByRole('button', { name: 'Next' }));
    await user.click(within(dialog).getByRole('button', { name: 'Next' }));
    expect(within(dialog).getByRole('heading', { name: 'How fast are you?' })).toBeVisible();
    await user.click(within(dialog).getByRole('radio', { name: 'Sprint' }));
    await waitFor(() => expect(accounts.profiles.active).toBe('sprint'));
    expect(within(dialog).getByRole('radio', { name: 'Sprint' })).toBeChecked();
  });

  it('is in Dutch with the Dutch verdict words', async () => {
    const user = userEvent.setup();
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts({ onboarded: false }) });
    const dialog = await screen.findByRole('dialog', { name: 'Welkom bij Sprinter' });
    expect(within(dialog).getByText('Stap 1 van 3')).toBeInTheDocument();
    expect(within(dialog).getByRole('heading', { name: 'Een gok, geen belofte' })).toBeVisible();
    await user.click(within(dialog).getByRole('button', { name: 'Volgende' }));
    expect(dialog).toHaveTextContent('GA als je tijd genoeg hebt, KRAP als het krap is, STOP');
    expect(within(dialog).getByRole('button', { name: 'Overslaan' })).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Volgende' }));
    expect(within(dialog).getByRole('button', { name: 'Klaar' })).toBeInTheDocument();
  });

  it('Settings opens it again', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ onboarded: true });
    await renderApp({ accounts, hash: '#/settings' });
    await user.click(await screen.findByRole('button', { name: 'Show the introduction again' }));
    const dialog = screen.getByRole('dialog', { name: 'Welcome to Sprinter' });
    await user.click(within(dialog).getByRole('button', { name: 'Skip' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.settingsWrites).toEqual([{ onboarded: true }]);
    // Focus goes back to the button that opened it.
    expect(screen.getByRole('button', { name: 'Show the introduction again' })).toHaveFocus();
  });
});
