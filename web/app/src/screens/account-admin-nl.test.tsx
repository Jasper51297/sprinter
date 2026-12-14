// The account and admin screens in Dutch: headings, the account's own data, counts as real
// plurals, dates in Dutch, and the security events and audit log in words.
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { renderApp } from '../test/helpers.tsx';
import { memoryAccounts } from '../test/server.ts';

describe('the account screen in Dutch', () => {
  it('shows its sections, passkeys and sessions in Dutch', async () => {
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts(), hash: '#/account' });
    expect(await screen.findByRole('heading', { name: 'Account' })).toBeInTheDocument();
    expect(screen.getByTestId('whoami')).toHaveTextContent('Ingelogd als rider');
    expect(screen.getByText(/Account aangemaakt op/)).toHaveTextContent(
      'Ingelogd als rider. Account aangemaakt op 14 nov 2026.',
    );
    expect(screen.getByRole('heading', { name: 'Toegangssleutels' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Waar je bent ingelogd' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Herstelcodes' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Uitloggen' })).toBeInTheDocument();
    expect(await screen.findByRole('list', { name: 'Je toegangssleutels' })).toBeInTheDocument();
    const sessions = await screen.findByRole('list', { name: 'Waar je bent ingelogd' });
    expect(within(sessions).getByText('Deze browser')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Al mijn gegevens exporteren' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'privacyverklaring' })).toBeInTheDocument();
  });

  it('refuses a mistyped username in Dutch', async () => {
    const user = userEvent.setup();
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts(), hash: '#/account' });
    await user.type(
      await screen.findByLabelText('Typ ter bevestiging je gebruikersnaam (rider)'),
      'someone',
    );
    await user.click(screen.getByRole('button', { name: 'Mijn account verwijderen' }));
    expect(
      await screen.findByText('Typ ter bevestiging je gebruikersnaam precies zoals hij is.'),
    ).toBeInTheDocument();
  });
});

describe('the admin screen in Dutch', () => {
  it('shows accounts with real plurals, the sign-up view and the audit log in Dutch', async () => {
    setLanguageChoice('nl');
    const accounts = memoryAccounts({ role: 'admin' });
    await renderApp({ accounts, hash: '#/admin' });
    expect(await screen.findByRole('heading', { name: 'Beheer' })).toBeInTheDocument();
    const list = await screen.findByRole('list', { name: 'Accounts' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('beheerder');
    expect(rows[0]).toHaveTextContent('jij');
    expect(rows[0]).toHaveTextContent('12 uitkomsten · 1 toegangssleutel · 2 sessies');
    const view = await screen.findByLabelText('Nieuwe accounts tot nu toe');
    expect(view).toHaveTextContent('Accounts2 van maximaal 200');
    expect(view).toHaveTextContent('Daglimiet weigerde voor het laatst een nieuw accountnooit');
    expect(screen.getByRole('radio', { name: 'Alleen met een uitnodigingslink' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Uitnodigingslink maken' })).toBeVisible();
    expect(await screen.findByRole('list', { name: 'Auditlogboek' })).toBeInTheDocument();
  });

  it('says a whole number is needed, with the Dutch number format', async () => {
    const user = userEvent.setup();
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts({ role: 'admin' }), hash: '#/admin' });
    const field = await screen.findByLabelText('Maximaal aantal accounts');
    await user.clear(field);
    await user.type(field, '0');
    await user.click(
      screen.getByRole('button', { name: 'Instellingen voor nieuwe accounts opslaan' }),
    );
    expect(
      await screen.findByText(
        'Maximaal aantal accounts: een geheel getal van 1 tot en met 100.000.',
      ),
    ).toBeInTheDocument();
  });
});
