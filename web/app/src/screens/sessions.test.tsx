// Tabs, links, sessions that end, step-up limits, and what the account and admin screens say
// about recovery (the security review of the accounts app).
import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useStepUpPrompt } from '../auth.tsx';
import { ErrorBoundary } from '../components/ErrorBoundary.tsx';
import { ApiFailure } from '../engine/http.ts';
import { render } from '@testing-library/react';
import {
  ACCOUNT_ID,
  freshStore,
  renderApp,
  SAMPLE,
  saveSearch,
  searchSample,
  sharedChannel,
  TOKEN,
} from '../test/helpers.tsx';
import { fixtureEngine, GOOD_CODE, GOOD_LINK, memoryAccounts } from '../test/server.ts';

const BOB = 'acct0002bobbobbobbobbobb';
const tick = (): Promise<void> => new Promise((r) => setTimeout(r, 20));

/** Another tab signs in as bob: the cookie, shared by every tab, is now bob's. */
function switchToBob(accounts: ReturnType<typeof memoryAccounts>): void {
  const account = accounts.auth.account;
  if (account === null) {
    throw new Error('signed out');
  }
  accounts.auth = { ...accounts.auth, account: { ...account, id: BOB, username: 'bob' } };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('a link token in the address', () => {
  it('is gone from the address before the first request', async () => {
    const accounts = memoryAccounts({ signedIn: false });
    const real = accounts.account.state;
    const seen: string[] = [];
    accounts.account.state = () => {
      seen.push(window.location.hash);
      return real();
    };
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    expect(await screen.findByText(/You opened a recovery link/)).toBeInTheDocument();
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every((hash) => !hash.includes(GOOD_LINK))).toBe(true);
  });

  it('never stays in the history, whatever screen follows (a recovery session here)', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await accounts.account.recover('rider', GOOD_CODE); // a recovery session already open
    window.location.hash = '#/search';
    const before = window.history.length;
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    expect(await screen.findByRole('heading', { name: 'Add a new passkey' })).toBeInTheDocument();
    expect(window.location.hash).toBe('#/recover');
    // One entry for the link's address, replaced in place: none was pushed with the token.
    expect(window.history.length).toBe(before + 1);
    await user.click(screen.getByRole('button', { name: 'Add passkey' }));
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
    const back = new Promise<string>((resolve) =>
      window.addEventListener('hashchange', () => resolve(window.location.hash), { once: true }),
    );
    window.history.back();
    expect(await back).not.toContain(GOOD_LINK);
  });

  it('a trailing "." from an e-mail is dropped, and the link still works', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}.` });
    expect(window.location.hash).toBe('#/recover');
    await user.click(await screen.findByRole('button', { name: 'Use this recovery link' }));
    expect(await screen.findByRole('heading', { name: 'Add a new passkey' })).toBeInTheDocument();
  });

  it('an incomplete link says so and leaves the address', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/recover/abc.' });
    expect(window.location.hash).toBe('#/recover');
    expect(await screen.findByText(/This recovery link is incomplete/)).toBeInTheDocument();
    expect(screen.getByLabelText('Recovery code')).toBeInTheDocument();
  });

  it('a link opened while signed in is dropped', async () => {
    const { links } = await renderApp({ hash: `#/invite/${'I'.repeat(43)}` });
    expect(await screen.findByRole('heading', { name: 'You are signed in' })).toBeInTheDocument();
    expect(window.location.hash).toBe('#/signup');
    await waitFor(() => expect(links.current()).toBeNull());
  });
});

describe('a recovery session names the account', () => {
  it('shows whose account is being recovered, with a way out; the header names it after', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false, username: 'mallory' });
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    await user.click(await screen.findByRole('button', { name: 'Use this recovery link' }));
    const note = await screen.findByText(/Recovering the account/);
    expect(note).toHaveTextContent('Recovering the account mallory.');
    expect(screen.getByRole('button', { name: 'Not my account: cancel' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Add passkey' }));
    expect(await screen.findByTestId('whoami')).toHaveTextContent('Signed in as mallory');
  });

  it('"Not my account" ends the recovery session', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false, username: 'mallory' });
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    await user.click(await screen.findByRole('button', { name: 'Use this recovery link' }));
    await user.click(await screen.findByRole('button', { name: 'Not my account: cancel' }));
    expect(await screen.findByText('Recovery cancelled.')).toBeInTheDocument();
    expect(accounts.auth.account).toBeNull();
    expect(accounts.passkeys).toHaveLength(1);
  });
});

describe('another tab changes the account', () => {
  it('a search made after the switch is not saved under the old account; the app switches', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    const accounts = memoryAccounts();
    await renderApp({ accounts, store });
    await screen.findByText(/Timetable: 3 h old/);
    switchToBob(accounts);
    await searchSample(user).catch(() => undefined);
    await waitFor(() => expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as bob'));
    expect(await store.get('lastSearch')).toBeUndefined();
    await user.click(screen.getByRole('link', { name: 'Settings' }));
    expect(await screen.findByText('Signed in as bob.')).toBeInTheDocument();
  });

  it('a message from another tab makes this one ask again', async () => {
    const channel = sharedChannel();
    const accounts = memoryAccounts();
    await renderApp({ accounts, channel });
    expect(await screen.findByTestId('whoami')).toHaveTextContent('rider');
    switchToBob(accounts);
    act(() => channel.announce()); // the other tab signed in
    await waitFor(() => expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as bob'));
  });

  it('this tab tells the others after a sign-in and a sign-out', async () => {
    const user = userEvent.setup();
    const channel = sharedChannel();
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), channel });
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    await screen.findByTestId('whoami');
    expect(channel.announced).toBe(1);
    await user.click(screen.getByRole('link', { name: 'Settings' }));
    await user.click(await screen.findByRole('link', { name: /^Account:/ }));
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    await screen.findByText('Signed out.');
    expect(channel.announced).toBe(2);
  });

  it('coming back to the tab asks again', async () => {
    const accounts = memoryAccounts();
    await renderApp({ accounts });
    expect(await screen.findByTestId('whoami')).toHaveTextContent('rider');
    switchToBob(accounts);
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await waitFor(() => expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as bob'));
  });

  it('an account-changed answer switches, and drops what was shown for the old account', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await saveSearch(store); // rider's
    const engine = fixtureEngine();
    const accounts = memoryAccounts();
    await renderApp({ accounts, store, engine, hash: '#/results' });
    expect(await screen.findByRole('region', { name: 'Sprinter bets' })).toBeInTheDocument();
    switchToBob(accounts);
    engine.failure = new ApiFailure('account-changed', 'Another tab.', 409);
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as bob'));
    expect(screen.queryByRole('region', { name: 'Sprinter bets' })).toBeNull();
    expect(((await store.get('lastSearch')) as { accountId: string }).accountId).toBe(ACCOUNT_ID);
  });

  it("nothing loaded for the old account stays on screen (the account screen's passkeys)", async () => {
    const accounts = memoryAccounts();
    await renderApp({ accounts, hash: '#/account' });
    const list = await screen.findByRole('list', { name: 'Your passkeys' });
    expect(within(list).getByText('Phone')).toBeInTheDocument();
    switchToBob(accounts);
    accounts.passkeys = [
      {
        id: 'pkey0077abcdefghijklmnop',
        label: 'Bob key',
        createdAt: 1,
        lastUsedAt: null,
        synced: true,
      },
    ];
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await waitFor(() => expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as bob'));
    expect(await screen.findByText('Bob key')).toBeInTheDocument();
    expect(screen.queryByText('Phone')).toBeNull();
  });

  it('names the signed-in account to the HTTP layer, and nobody once signed out', async () => {
    const user = userEvent.setup();
    const { accountHolder } = await renderApp({ hash: '#/account' });
    await waitFor(() => expect(accountHolder.get()).toBe(ACCOUNT_ID));
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    await screen.findByText('Signed out.');
    expect(accountHolder.get()).toBeNull();
  });
});

describe('the latest search leaves the phone whenever nobody is signed in', () => {
  it('after a session that ended by itself', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await saveSearch(store);
    const accounts = memoryAccounts();
    await renderApp({ accounts, store, hash: '#/results' });
    await screen.findByText(/Timetable: 3 h old/);
    accounts.endSession(); // "Sign out everywhere else" from another device
    await user.click(screen.getByRole('link', { name: 'Settings' }));
    await user.click(await screen.findByRole('link', { name: /^Account:/ }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    await waitFor(async () => expect(await store.get('lastSearch')).toBeUndefined());
  });

  it('when the app starts signed out', async () => {
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, accounts: memoryAccounts({ signedIn: false }) });
    await screen.findByRole('heading', { name: 'Sign in' });
    await waitFor(async () => expect(await store.get('lastSearch')).toBeUndefined());
  });
});

describe('step-up limits', () => {
  it('the dialog names the waiting action', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    await user.click(screen.getByRole('button', { name: /Make new codes/ }));
    expect(await screen.findByRole('dialog')).toHaveTextContent(
      'To make new recovery codes, Sprinter needs a fresh check with your passkey.',
    );
  });

  it('a waiting request is dropped when the check is not confirmed in time', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account', stepUpWaitMs: 100 });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    await user.click(screen.getByRole('button', { name: /Make new codes/ }));
    await screen.findByRole('dialog');
    expect(
      await screen.findByText('Not done: The passkey check was not confirmed in time. Try again.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a waiting request settles when the screens close', async () => {
    const { result, unmount } = renderHook(() => useStepUpPrompt(60_000));
    let pending!: Promise<void>;
    act(() => {
      pending = result.current.stepUp('delete your account');
    });
    expect(result.current.request?.actions).toEqual(['delete your account']);
    unmount();
    await expect(pending).rejects.toMatchObject({ kind: 'refused' });
  });

  it('a new passkey after a step-up needs a fresh tap; it is not made without one', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'Add a passkey' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('To add a passkey');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm with passkey' }));
    expect(
      await screen.findByText('Passkey check done. Tap the button again to make the new passkey.'),
    ).toBeInTheDocument();
    expect(accounts.calls.filter((c) => c === 'addPasskey')).toHaveLength(1);
    expect(accounts.passkeys).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Add a passkey' }));
    expect(await screen.findByText('Passkey "Passkey" added.')).toBeInTheDocument();
  });
});

describe('the claim', () => {
  it('can use a typed token even when the phone holds one; the token field is not remembered', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await store.set('deviceToken', 'stored-but-wrong-token-1');
    const accounts = memoryAccounts({ signedIn: false, claimable: true });
    await renderApp({ accounts, store });
    await user.click(await screen.findByRole('button', { name: 'Use a different token' }));
    const field = screen.getByLabelText('Device token');
    expect(field).toHaveAttribute('autocomplete', 'one-time-code');
    expect(screen.getByLabelText('Username')).toHaveAttribute('autocomplete', 'off');
    await user.type(field, TOKEN);
    await user.type(screen.getByLabelText('Username'), 'owner1');
    await user.click(screen.getByRole('checkbox', { name: /I have read the privacy notice/ }));
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Your account is ready' })).toBeVisible();
    expect(accounts.claims[0]?.token).toBe(TOKEN);
    expect(await store.get('legacyOwner')).toBe(accounts.auth.account?.id);
  });

  it('when someone else claimed it meanwhile, the sign-in screen follows with the reason', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false, claimable: true });
    await renderApp({ accounts });
    await user.type(await screen.findByLabelText('Device token'), TOKEN);
    await user.type(screen.getByLabelText('Username'), 'owner1');
    await user.click(screen.getByRole('checkbox', { name: /I have read the privacy notice/ }));
    accounts.auth = { ...accounts.auth, claimable: false, signUp: 'open' };
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByText('This Sprinter server already has its admin account.')).toBeVisible();
  });

  it("removes all the single-user app's leftovers once an admin exists", async () => {
    const store = await freshStore();
    await store.set('deviceToken', TOKEN);
    await store.set('profiles', { running: { flatPaceMps: 4 } });
    await store.set('activeProfile', 'sprint');
    await renderApp({ store, accounts: memoryAccounts({ signedIn: false }) });
    await screen.findByRole('heading', { name: 'Sign in' });
    await waitFor(async () => {
      expect(await store.get('deviceToken')).toBeUndefined();
      expect(await store.get('profiles')).toBeUndefined();
      expect(await store.get('activeProfile')).toBeUndefined();
    });
  });
});

describe('recovery and security events', () => {
  it('the account screen lists security events with who did them, older on request', async () => {
    const user = userEvent.setup();
    await renderApp({ hash: '#/account' });
    const list = await screen.findByRole('list', { name: 'Security events' });
    const items = within(list).getAllByRole('listitem');
    // The server names the admin who created the link as the actor of its use.
    expect(items[0]).toHaveTextContent('Recovery link (created by an admin) used to add a passkey');
    expect(items[0]).not.toHaveTextContent('by an admin used');
    expect(items[1]).toHaveTextContent('Recovery link created for this account by an admin');
    await user.click(screen.getByRole('button', { name: 'Older events' }));
    expect(await within(list).findByText(/Passkey added by you/)).toBeInTheDocument();
    expect(screen.getByText(/an admin can create a recovery link for any account/)).toBeVisible();
  });

  it('the privacy notice says an admin can recover any account, and where its use shows', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/privacy' });
    expect(await screen.findByText(/can create a recovery link for\s+any account/)).toBeVisible();
    expect(screen.getByText(/listed under "Recent security events"/)).toBeVisible();
  });

  it('passkey names are shown without invisible formatting characters', async () => {
    const accounts = memoryAccounts();
    const first = accounts.passkeys[0];
    if (first === undefined) {
      throw new Error('no passkey');
    }
    accounts.passkeys = [{ ...first, label: 'Phone\u202Eenoh\u200B' }];
    await renderApp({ accounts, hash: '#/account' });
    const list = await screen.findByRole('list', { name: 'Your passkeys' });
    expect(within(list).getByText('Phoneenoh')).toBeInTheDocument();
    expect(list.textContent).not.toMatch(/[\u202E\u200B]/);
  });
});

describe('the error boundary', () => {
  it('shows a message instead of a blank page when a screen throws', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const Broken = (): never => {
      throw new Error('server content');
    };
    render(
      <ErrorBoundary>
        <Broken />
      </ErrorBoundary>,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Something went wrong in the app.');
    expect(document.body.textContent).not.toContain('server content');
  });
});

describe('the sample search still works signed in', () => {
  it('saves the latest search under the account that made it', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await renderApp({ store });
    await searchSample(user);
    await act(tick);
    const saved = (await store.get('lastSearch')) as {
      accountId: string;
      pages: { view: unknown }[];
    };
    expect(saved.accountId).toBe(ACCOUNT_ID);
    expect(saved.pages[0]?.view).toMatchObject({ snapshotId: SAMPLE.snapshotId });
  });
});
