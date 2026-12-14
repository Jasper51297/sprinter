// The comfort and accessibility pieces of the shell: the update banner, the one-time iPhone
// install hint, the step-up dialog's focus (kept inside, Escape, returned afterwards), the skip
// link, and the language of the whole page.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { UpdateSignal } from '../App.tsx';
import { RiskIcon } from '../components/Indicators.tsx';
import { iosSafariNotInstalled } from '../components/InstallHint.tsx';
import { riskText } from '../domain/present.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { freshStore, renderApp } from '../test/helpers.tsx';
import { memoryAccounts } from '../test/server.ts';

function updateSignal(): UpdateSignal & { make(): void; applied: number } {
  let ready = false;
  const listeners = new Set<() => void>();
  const signal = {
    applied: 0,
    subscribe(l: () => void) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    ready: () => ready,
    apply() {
      signal.applied += 1;
    },
    make() {
      ready = true;
      listeners.forEach((l) => l());
    },
  };
  return signal;
}

describe('a new version', () => {
  it('shows a banner with a reload button, and only then', async () => {
    const user = userEvent.setup();
    const updates = updateSignal();
    await renderApp({ updates });
    await screen.findByRole('heading', { name: 'Plan a journey' });
    expect(screen.queryByText('A new version of Sprinter is ready.')).toBeNull();
    act(() => updates.make());
    expect(screen.getByText('A new version of Sprinter is ready.')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Reload to update' }));
    expect(updates.applied).toBe(1);
  });
});

describe('the iPhone install hint', () => {
  const UA = {
    safari:
      'Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1',
    chrome:
      'Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 Safari/604.1',
    ipad: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15',
    android:
      'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36',
  };

  it('applies to Safari on iOS and iPadOS, not installed', () => {
    expect(iosSafariNotInstalled({ userAgent: UA.safari, maxTouchPoints: 5 }, false)).toBe(true);
    expect(iosSafariNotInstalled({ userAgent: UA.ipad, maxTouchPoints: 5 }, false)).toBe(true);
    expect(iosSafariNotInstalled({ userAgent: UA.ipad, maxTouchPoints: 0 }, false)).toBe(false);
    expect(iosSafariNotInstalled({ userAgent: UA.chrome, maxTouchPoints: 5 }, false)).toBe(false);
    expect(iosSafariNotInstalled({ userAgent: UA.android, maxTouchPoints: 5 }, false)).toBe(false);
    const installed = { userAgent: UA.safari, maxTouchPoints: 5, standalone: true };
    expect(iosSafariNotInstalled(installed, false)).toBe(false);
    expect(iosSafariNotInstalled({ userAgent: UA.safari, maxTouchPoints: 5 }, true)).toBe(false);
  });

  it('shows once, and "Got it" hides it for good on this phone', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await renderApp({ store, offerInstall: true });
    expect(await screen.findByText('Add Sprinter to your Home Screen')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Got it' }));
    expect(screen.queryByText('Add Sprinter to your Home Screen')).toBeNull();
    await waitFor(async () => expect(await store.get('installHint')).toBe(true));
  });

  it('stays hidden once dismissed, and where it does not apply', async () => {
    const store = await freshStore();
    await store.set('installHint', true);
    await renderApp({ store, offerInstall: true });
    await screen.findByRole('heading', { name: 'Plan a journey' });
    expect(screen.queryByText('Add Sprinter to your Home Screen')).toBeNull();
  });

  it('also shows before signing in, in Dutch on a Dutch phone', async () => {
    setLanguageChoice('nl');
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), offerInstall: true });
    expect(await screen.findByText('Zet Sprinter op je beginscherm')).toBeVisible();
  });
});

describe('the step-up dialog', () => {
  it('keeps focus inside, closes with Escape, and gives focus back', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    const make = screen.getByRole('button', { name: /Make new codes/ });
    await user.click(make);
    const dialog = await screen.findByRole('dialog', { name: 'Confirm it is you' });
    const confirm = within(dialog).getByRole('button', { name: 'Confirm with passkey' });
    const cancel = within(dialog).getByRole('button', { name: 'Cancel' });
    expect(confirm).toHaveFocus();
    await user.tab();
    expect(cancel).toHaveFocus();
    await user.tab();
    expect(confirm).toHaveFocus();
    await user.tab({ shift: true });
    expect(cancel).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(
      await screen.findByText('Not done: It needs a check with your passkey first.'),
    ).toBeVisible();
    // The button that opened it is gone with its question: focus is on the main content.
    await waitFor(() => expect(document.getElementById('main')).toHaveFocus());
  });
});

describe('the step-up dialog over the app', () => {
  it('makes everything behind it inert, pulls focus back in, and Escape works from anywhere', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account', offerInstall: true });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    await user.click(screen.getByRole('button', { name: /Make new codes/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm it is you' });
    const behind = ['.bottom-nav', '.app-header', '#main', '.install-hint'].map((q) =>
      document.querySelector(q),
    );
    for (const el of behind) {
      expect(el).toHaveAttribute('inert');
    }
    // Focus that lands behind the dialog (a click on the backdrop, then Tab) comes back in.
    act(() => document.querySelector<HTMLElement>('.skip-link')?.focus());
    expect(dialog.contains(document.activeElement)).toBe(true);
    // Escape with focus on the page itself still closes it.
    act(() => (document.activeElement as HTMLElement | null)?.blur());
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    for (const el of behind) {
      expect(el).not.toHaveAttribute('inert');
    }
  });
});

describe('the page', () => {
  it('has a skip link to the main content and follows the language in <html lang>', async () => {
    const user = userEvent.setup();
    await renderApp();
    await screen.findByRole('heading', { name: 'Plan a journey' });
    await user.click(screen.getByRole('button', { name: 'Skip to content' }));
    expect(document.getElementById('main')).toHaveFocus();
    expect(document.documentElement.lang).toBe('en');
    act(() => setLanguageChoice('nl'));
    expect(document.documentElement.lang).toBe('nl');
    expect(screen.getByRole('button', { name: 'Naar de inhoud' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Hoofdmenu' })).toBeInTheDocument();
  });
});

describe('what Settings says about the location', () => {
  it('says it is used only on the phone, on request, and never sent', async () => {
    await renderApp({ hash: '#/settings' });
    const line = await screen.findByText(/^No analytics and no third-party servers/);
    expect(line).toHaveTextContent(
      'Your location is used only on this phone, when you tap “Use my location”, and is never sent.',
    );
    expect(line).not.toHaveTextContent(/no location/i);
  });
});

describe('the chance band (high: 90 % or more, medium: 70 % or more, low: under that)', () => {
  it('shows a high chance as good and a low chance as a warning, in words and icon', () => {
    const { container: high } = render(<RiskIcon band="high" known />);
    expect(high.firstChild).toHaveTextContent('✓');
    expect(high.firstChild).toHaveClass('ok');
    const { container: low } = render(<RiskIcon band="low" known />);
    expect(low.firstChild).toHaveTextContent('!!');
    expect(low.firstChild).toHaveClass('bad');
    expect(riskText({ pMake: 0.64, band: 'low' })).toBe('64 % chance (low)');
    setLanguageChoice('nl');
    expect(riskText({ pMake: 0.64, band: 'low' })).toBe('64% kans (klein)');
    expect(riskText({ pMake: 0.93, band: 'high' })).toBe('93% kans (groot)');
    expect(riskText({ pMake: 0.79, band: 'medium' })).toBe('79% kans (redelijk)');
  });
});
