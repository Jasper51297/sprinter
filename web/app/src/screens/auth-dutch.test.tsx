// The sign-in screens, the privacy notice, the recovery codes and the step-up dialog in Dutch:
// what they say, the operator's Dutch placeholders, and a failure message that follows a change
// of language while it is on screen.
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { stepUpActionText } from '../auth.tsx';
import { RecoveryCodes } from '../components/RecoveryCodes.tsx';
import { StepUpDialog } from '../components/StepUpDialog.tsx';
import { ApiFailure } from '../engine/http.ts';
import { passkeyErrorText } from '../engine/passkey.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { renderApp } from '../test/helpers.tsx';
import { memoryAccounts } from '../test/server.ts';

describe('the sign-in screens in Dutch', () => {
  it('sign in, with the links to sign-up and recovery', async () => {
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts({ signedIn: false }) });
    expect(await screen.findByRole('heading', { name: 'Inloggen' })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Inloggen met een toegangssleutel' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Account aanmaken' })).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Toegangssleutel kwijt? Herstel je account' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Privacyverklaring' })).toBeInTheDocument();
  });

  it('sign-up checks the username and the privacy notice in Dutch', async () => {
    setLanguageChoice('nl');
    const user = userEvent.setup();
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/signup' });
    expect(await screen.findByRole('heading', { name: 'Account aanmaken' })).toBeInTheDocument();
    await user.type(screen.getByLabelText('Gebruikersnaam'), 'x');
    await user.click(
      screen.getByRole('button', { name: 'Account aanmaken met een toegangssleutel' }),
    );
    const problems = await screen.findByRole('alert');
    expect(problems).toHaveTextContent('Een gebruikersnaam heeft 3–24 letters, cijfers, - of _.');
    expect(problems).toHaveTextContent(
      'Ga akkoord met de privacyverklaring om een account aan te maken.',
    );
  });

  it('a failure on screen follows a change of language', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts });
    accounts.failure = new ApiFailure('passkey', () =>
      passkeyErrorText(new DOMException('x', 'NotAllowedError'), false),
    );
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The passkey request was cancelled or timed out.',
    );
    act(() => setLanguageChoice('nl'));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Het verzoek voor de toegangssleutel is geannuleerd of verlopen.',
    );
  });
});

describe('the privacy notice in Dutch', () => {
  it('uses the Dutch placeholders, the retention from the server and the safety note', async () => {
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/privacy' });
    expect(await screen.findByRole('heading', { name: 'Privacyverklaring' })).toBeInTheDocument();
    expect(screen.getByText(/beheerd door \[naam van de verantwoordelijke\]/)).toBeInTheDocument();
    expect(screen.getByText(/contact op via \[contactadres\]/)).toBeInTheDocument();
    expect(screen.getByText(/niet is gebruikt gedurende 548 dagen/)).toBeInTheDocument();
    expect(
      screen.getByText(/loopt af 30 dagen na het laatste gebruik, en uiterlijk 180 dagen/),
    ).toBeInTheDocument();
    expect(screen.getByText(/geen informatie van NS/)).toBeInTheDocument();
  });

  it("shows the operator's Dutch texts where the server sends them", async () => {
    setLanguageChoice('nl');
    const operator = {
      name: { en: 'Example Foundation', nl: 'Stichting Voorbeeld' },
      contact: { en: 'privacy@example.org', nl: 'privacy@example.org' },
      backupRetention: { en: '30 days', nl: '30 dagen' },
      proxyLogs: null,
    };
    await renderApp({ accounts: memoryAccounts({ signedIn: false, operator }), hash: '#/privacy' });
    expect(await screen.findByText(/beheerd door Stichting Voorbeeld/)).toBeInTheDocument();
    expect(screen.getByText(/worden verwijderd: 30 dagen/)).toBeInTheDocument();
    expect(screen.getByText(/\[wat de proxy voor de server logt/)).toBeInTheDocument();
  });
});

describe('recovery codes and the step-up dialog in Dutch', () => {
  it('the step-up dialog names the waiting actions in Dutch, and any other text as it is', () => {
    setLanguageChoice('nl');
    render(
      <StepUpDialog
        actions={['auth.action.addPasskey', 'auth.action.deleteOwnAccount']}
        confirm={() => Promise.resolve()}
        onCancel={() => undefined}
      />,
    );
    const dialog = screen.getByRole('dialog');
    expect(
      within(dialog).getByRole('heading', { name: 'Bevestig dat jij het bent' }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent(
      'Om een toegangssleutel toe te voegen en om je account te verwijderen heeft Sprinter een ' +
        'nieuwe controle met je toegangssleutel nodig.',
    );
    expect(
      within(dialog).getByRole('button', { name: 'Bevestigen met toegangssleutel' }),
    ).toBeInTheDocument();
    expect(stepUpActionText('delete your account')).toBe('delete your account');
  });

  it('the recovery codes are shown once, with Dutch texts', () => {
    setLanguageChoice('nl');
    render(<RecoveryCodes codes={['aaaa-bbbb', 'cccc-dddd']} onSaved={() => undefined} first />);
    expect(screen.getByRole('heading', { name: 'Je account is klaar' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Herstelcodes' })).toHaveTextContent('aaaa-bbbb');
    expect(screen.getByRole('button', { name: 'Ik heb ze bewaard' })).toBeInTheDocument();
  });
});
