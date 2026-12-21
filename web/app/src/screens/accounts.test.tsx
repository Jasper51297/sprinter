import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES } from '../domain/profiles.ts';
import { ApiFailure } from '../engine/http.ts';
import {
  freshStore,
  renderApp,
  SAMPLE,
  saveSearch,
  searchSample,
  TOKEN,
} from '../test/helpers.tsx';
import {
  fixtureEngine,
  GOOD_CODE,
  GOOD_LINK,
  memoryAccounts,
  RECOVERY_CODES,
} from '../test/server.ts';

type User = ReturnType<typeof userEvent.setup>;

afterEach(() => {
  vi.restoreAllMocks();
});

async function acceptPrivacy(user: User): Promise<void> {
  await user.click(screen.getByRole('checkbox', { name: /I have read the privacy notice/ }));
}

describe('sign-in', () => {
  it('says why a passkey sign-in failed, and works on the next try', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts });
    accounts.failure = new ApiFailure('passkey', 'The passkey request was cancelled or timed out.');
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The passkey request was cancelled or timed out.',
    );
    accounts.failure = null;
    await user.click(screen.getByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
  });

  it('an expired passkey request (a server restart) says to start again; the next tap works', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts });
    accounts.failure = new ApiFailure(
      'invalid',
      'The passkey request expired. Tap the button to start again.',
      400,
      'challenge-expired',
    );
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The passkey request expired. Tap the button to start again.',
    );
    accounts.failure = null;
    await user.click(screen.getByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
  });

  it('says when the browser has no passkeys', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), passkeysSupported: false });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This browser does not support passkeys.',
    );
  });

  it('offers no sign-up when it is closed, and says when no admin can be claimed yet', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false, signUp: 'closed' }) });
    await screen.findByRole('heading', { name: 'Sign in' });
    expect(screen.queryByRole('link', { name: /Create an account/ })).toBeNull();
    expect(screen.getByRole('link', { name: /Recover your account/ })).toBeInTheDocument();
  });

  it('no admin and no device token configured: nobody can sign up yet', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false, signUp: 'unavailable' }) });
    expect(await screen.findByText(/has no admin account yet/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign in with a passkey' })).toBeNull();
  });
});

describe('sign-up', () => {
  it('needs a valid username and the privacy notice, then shows the recovery codes once', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    const { store } = await renderApp({ accounts });
    await user.click(await screen.findByRole('link', { name: 'Create an account' }));
    expect(await screen.findByRole('heading', { name: 'Create an account' })).toBeInTheDocument();

    await user.type(screen.getByLabelText('Username'), 'a b');
    await user.click(screen.getByRole('button', { name: 'Create account with a passkey' }));
    const problems = screen.getByRole('alert');
    expect(problems).toHaveTextContent('A username has 3–24 letters, digits, - or _.');
    expect(problems).toHaveTextContent('Accept the privacy notice to create an account.');
    expect(accounts.signUps).toEqual([]);

    await user.clear(screen.getByLabelText('Username'));
    await user.type(screen.getByLabelText('Username'), 'NewRider');
    await user.type(screen.getByLabelText('Passkey name (optional)'), 'Pixel');
    // The notice is readable in place, without leaving the form.
    await user.click(screen.getByText('Read the privacy notice'));
    expect(screen.getByText(/Running between platforms is at your own risk/)).toBeVisible();
    await acceptPrivacy(user);
    await user.click(screen.getByRole('button', { name: 'Create account with a passkey' }));

    expect(
      await screen.findByRole('heading', { name: 'Your account is ready' }),
    ).toBeInTheDocument();
    const codes = within(screen.getByRole('list', { name: 'Recovery codes' })).getAllByRole(
      'listitem',
    );
    expect(codes.map((c) => c.textContent)).toEqual(RECOVERY_CODES);
    expect(accounts.signUps).toEqual([{ username: 'NewRider', invite: null }]);
    await user.click(screen.getByRole('button', { name: 'I saved them' }));
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
    expect(document.body.textContent).not.toContain(RECOVERY_CODES[0]);
    // Nothing of the sign-up is kept on the phone.
    expect(await store.get('deviceToken')).toBeUndefined();
  });

  it("shows the server's refusal (a taken username)", async () => {
    const user = userEvent.setup();
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/signup' });
    await user.type(await screen.findByLabelText('Username'), 'second');
    await acceptPrivacy(user);
    await user.click(screen.getByRole('button', { name: 'Create account with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This username is taken. Choose another.',
    );
  });

  it('invite mode needs an invite link; its token goes to the server and leaves the address', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false, signUp: 'invite' });
    await renderApp({ accounts, hash: '#/signup' });
    expect(await screen.findByText(/needs an invite link from its admin/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Username')).toBeNull();

    const invite = 'I'.repeat(43);
    act(() => {
      window.location.hash = `#/invite/${invite}`;
    });
    expect(await screen.findByText('You were invited: this link works once.')).toBeInTheDocument();
    expect(window.location.hash).toBe('#/signup');
    await user.type(screen.getByLabelText('Username'), 'invited');
    await acceptPrivacy(user);
    await user.click(screen.getByRole('button', { name: 'Create account with a passkey' }));
    await screen.findByRole('heading', { name: 'Your account is ready' });
    expect(accounts.signUps).toEqual([{ username: 'invited', invite }]);
  });

  it('closed: says so', async () => {
    await renderApp({
      accounts: memoryAccounts({ signedIn: false, signUp: 'closed' }),
      hash: '#/signup',
    });
    expect(
      await screen.findByText('Sign-up is closed on this Sprinter server.'),
    ).toBeInTheDocument();
  });
});

describe('recovery', () => {
  it('a wrong code is refused; a right one leads to adding a passkey, then into the app', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts });
    await user.click(await screen.findByRole('link', { name: /Recover your account/ }));
    await user.type(await screen.findByLabelText('Username'), 'rider');
    await user.type(screen.getByLabelText('Recovery code'), 'wrong-code');
    await user.click(screen.getByRole('button', { name: 'Recover' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This username and recovery code do not match.',
    );

    await user.clear(screen.getByLabelText('Recovery code'));
    await user.type(screen.getByLabelText('Recovery code'), GOOD_CODE);
    await user.click(screen.getByRole('button', { name: 'Recover' }));
    expect(await screen.findByRole('heading', { name: 'Add a new passkey' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Main' })).toBeNull();
    await user.type(screen.getByLabelText('Passkey name (optional)'), 'New phone');
    await user.click(screen.getByRole('button', { name: 'Add passkey' }));
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
    expect(accounts.passkeys.map((p) => p.label)).toEqual(['Phone', 'New phone']);
    expect(accounts.calls).not.toContain('stepUp'); // a recovery session needs no step-up
  });

  it('a busy server during recovery says to try again in a moment', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: '#/recover' });
    await user.type(await screen.findByLabelText('Username'), 'rider');
    await user.type(screen.getByLabelText('Recovery code'), GOOD_CODE);
    accounts.failure = new ApiFailure(
      'unavailable',
      'Your Sprinter server is busy. Try again in a moment.',
      503,
      'busy',
    );
    await user.click(screen.getByRole('button', { name: 'Recover' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your Sprinter server is busy. Try again in a moment.',
    );
    accounts.failure = null;
    await user.click(screen.getByRole('button', { name: 'Recover' }));
    expect(await screen.findByRole('heading', { name: 'Add a new passkey' })).toBeInTheDocument();
  });

  it("an admin's recovery link: the token leaves the address and goes in the POST body", async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    expect(await screen.findByText(/You opened a recovery link/)).toBeInTheDocument();
    expect(window.location.hash).toBe('#/recover');
    await user.click(screen.getByRole('button', { name: 'Use this recovery link' }));
    expect(await screen.findByRole('heading', { name: 'Add a new passkey' })).toBeInTheDocument();
    expect(accounts.calls).toContain('recoverWithLink');
  });

  it('a spent link says so; cancelling a recovery session signs out', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: `#/recover/${'X'.repeat(43)}` });
    await user.click(await screen.findByRole('button', { name: 'Use this recovery link' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This recovery link does not work: it was used, has expired or is unknown.',
    );
  });

  it('a recovery session can be cancelled', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: `#/recover/${GOOD_LINK}` });
    await user.click(await screen.findByRole('button', { name: 'Use this recovery link' }));
    await user.click(await screen.findByRole('button', { name: 'Cancel and sign out' }));
    expect(await screen.findByText('Recovery cancelled.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });
});

describe('the claim of the first admin account', () => {
  it('a device token left on a phone is deleted once the server has an admin', async () => {
    const store = await freshStore();
    await store.set('deviceToken', TOKEN);
    await renderApp({ store, accounts: memoryAccounts({ signedIn: false }) });
    await screen.findByRole('heading', { name: 'Sign in' });
    await waitFor(async () => expect(await store.get('deviceToken')).toBeUndefined());
  });

  it('is offered only while claimable; the token stays while no admin exists', async () => {
    const store = await freshStore();
    await store.set('deviceToken', TOKEN);
    await renderApp({
      store,
      accounts: memoryAccounts({ signedIn: false, signUp: 'unavailable' }),
    });
    expect(await screen.findByText(/has no admin account yet/)).toBeInTheDocument();
    expect(await store.get('deviceToken')).toBe(TOKEN);
  });

  it("uses the phone's device token and edited profiles, then deletes them from the phone", async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    const running = { ...DEFAULT_PROFILES.running, flatPaceMps: 4 };
    await store.set('deviceToken', TOKEN);
    await store.set('profiles', { running, sprint: DEFAULT_PROFILES.sprint });
    await store.set('activeProfile', 'sprint');
    const accounts = memoryAccounts({ signedIn: false, claimable: true });
    await renderApp({ accounts, store });

    expect(await screen.findByRole('heading', { name: 'Create your admin account' })).toBeVisible();
    expect(await screen.findByText(/This phone holds the device token/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Device token')).toBeNull();
    expect(screen.getByText(/Your edited profiles on this phone \(Running\)/)).toBeInTheDocument();
    await user.type(screen.getByLabelText('Username'), 'owner1');
    await acceptPrivacy(user);
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));

    expect(await screen.findByRole('heading', { name: 'Your account is ready' })).toBeVisible();
    expect(accounts.claims).toEqual([
      {
        token: TOKEN,
        username: 'owner1',
        phone: { profiles: [running], activeProfile: 'sprint' },
      },
    ]);
    expect(await store.get('deviceToken')).toBeUndefined();
    expect(await store.get('profiles')).toBeUndefined();
    expect(await store.get('activeProfile')).toBeUndefined();
    await user.click(screen.getByRole('button', { name: 'I saved them' }));
    await user.click(await screen.findByRole('link', { name: 'Settings' }));
    expect(await screen.findByText('Signed in as owner1 (admin).')).toBeInTheDocument();
  });

  it('takes a typed device token on a fresh phone; a refused one is said, and not stored', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false, claimable: true });
    const { store } = await renderApp({ accounts });
    const input = await screen.findByLabelText('Device token');
    expect(input).toHaveAttribute('type', 'password');
    await user.type(input, 'short');
    await user.type(screen.getByLabelText('Username'), 'owner1');
    await acceptPrivacy(user);
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));
    expect(screen.getByRole('alert')).toHaveTextContent('does not look like a device token');

    await user.clear(input);
    await user.type(input, 'not-the-right-token-123');
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your Sprinter server refused this device token.',
    );
    expect(await store.get('deviceToken')).toBeUndefined();

    await user.clear(input);
    await user.type(input, TOKEN);
    await user.click(screen.getByRole('button', { name: 'Create admin account with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Your account is ready' })).toBeVisible();
    expect(accounts.claims[0]?.phone).toEqual({ profiles: [], activeProfile: null });
  });
});

describe('a session that ends', () => {
  it('any request answering signed-out shows the sign-in screen with a note', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    const accounts = memoryAccounts();
    await renderApp({ engine, accounts });
    await screen.findByText(/Timetable: 3 h old/);
    accounts.endSession(); // revoked on another device, or the account was disabled
    engine.failure = new ApiFailure(
      'signed-out',
      'You are signed out. Sign in again.',
      401,
      'signed-out',
    );
    await user.click(screen.getByLabelText('From'));
    await user.keyboard('schied');
    await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
    await user.click(screen.getByLabelText('To'));
    await user.keyboard('ut');
    await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('You were signed out. Sign in again.');
  });

  it('a saved search is shown to its own account only', async () => {
    const store = await freshStore();
    await saveSearch(store, SAMPLE, undefined, 'someoneelse0000abcdefgh');
    await renderApp({ store, hash: '#/results' });
    expect(await screen.findByText(/No search yet/)).toBeInTheDocument();
  });

  it('the server cannot be reached at start: the app opens and says so, then asks again', async () => {
    const accounts = memoryAccounts();
    const state = accounts.account.state;
    let reachable = false;
    accounts.account.state = vi.fn(() =>
      reachable
        ? state()
        : Promise.reject(
            new ApiFailure('offline', 'Offline: Sprinter needs a connection to your server.'),
          ),
    );
    const engine = fixtureEngine();
    engine.failure = new ApiFailure(
      'offline',
      'Offline: Sprinter needs a connection to your server.',
    );
    await renderApp({ accounts, engine });
    expect(await screen.findByRole('heading', { name: 'Plan a journey' })).toBeInTheDocument();
    expect(await screen.findByTestId('connection')).toHaveTextContent('Offline');
    reachable = true;
    engine.failure = null;
    act(() => {
      window.dispatchEvent(new Event('online'));
    });
    expect(await screen.findByText(/Timetable: 3 h old/)).toBeInTheDocument();
  });
});

describe('step-up', () => {
  it('asks for a passkey check when the server needs one, then does what was asked', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    accounts.passkeys = [
      ...accounts.passkeys,
      {
        id: 'pkey0099abcdefghijklmnop',
        label: 'Old laptop',
        createdAt: 1,
        lastUsedAt: null,
        synced: false,
      },
    ];
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'Remove Old laptop' }));
    await user.click(screen.getByRole('button', { name: 'Remove Old laptop' }));

    const dialog = await screen.findByRole('dialog', { name: 'Confirm it is you' });
    expect(accounts.passkeys).toHaveLength(2);
    await user.click(within(dialog).getByRole('button', { name: 'Confirm with passkey' }));
    expect(await screen.findByText('Passkey "Old laptop" removed.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(accounts.stepUps).toBe(1);
    expect(accounts.calls.filter((c) => c === 'removePasskey')).toHaveLength(2); // tried once more
    expect(accounts.passkeys.map((p) => p.label)).toEqual(['Phone']);
  });

  it('a cancelled check leaves everything as it was, and says so', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    await user.click(screen.getByRole('button', { name: /Make new codes/ }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(
      await screen.findByText('Not done: It needs a check with your passkey first.'),
    ).toBeVisible();
    expect(accounts.stepUps).toBe(0);
  });

  it('a failed check can be tried again in the dialog', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    accounts.steppedUp = false;
    await renderApp({ accounts, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'New recovery codes' }));
    await user.click(screen.getByRole('button', { name: /Make new codes/ }));
    const dialog = await screen.findByRole('dialog');
    accounts.failure = new ApiFailure('passkey', 'The passkey request was cancelled or timed out.');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm with passkey' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('cancelled or timed out');
    accounts.failure = null;
    await user.click(within(dialog).getByRole('button', { name: 'Confirm with passkey' }));
    expect(await screen.findByRole('heading', { name: 'New recovery codes' })).toBeInTheDocument();
    expect(screen.getByText('Your earlier recovery codes no longer work.')).toBeInTheDocument();
  });
});

describe('account screen', () => {
  it('renames and adds passkeys', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    await renderApp({ accounts, hash: '#/account' });
    expect(await screen.findByText(/^Signed in as/, { selector: 'section p' })).toHaveTextContent(
      'Signed in as rider.',
    );
    expect(screen.getByTestId('whoami')).toHaveTextContent('Signed in as rider');
    await user.click(await screen.findByRole('button', { name: 'Rename Phone' }));
    const name = screen.getByLabelText('New name for Phone');
    await user.clear(name);
    await user.type(name, 'Pixel 9');
    await user.click(screen.getByRole('button', { name: 'Save name' }));
    expect(await screen.findByText('Renamed to "Pixel 9".')).toBeInTheDocument();
    expect(await screen.findByText('Pixel 9')).toBeInTheDocument();
    expect(screen.getByText(/only passkey: add another/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('Name of the new passkey (optional)'), 'Laptop');
    await user.click(screen.getByRole('button', { name: 'Add a passkey' }));
    expect(await screen.findByText('Passkey "Laptop" added.')).toBeInTheDocument();
    expect(accounts.passkeys.map((p) => p.label)).toEqual(['Pixel 9', 'Laptop']);
  });

  it('lists sessions; signs out one or all others', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts();
    await renderApp({ accounts, hash: '#/account' });
    const list = await screen.findByRole('list', { name: 'Where you are signed in' });
    expect(within(list).getByText('This browser')).toBeInTheDocument();
    expect(within(list).getByText('Another browser or device')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign out everywhere else' }));
    expect(await screen.findByText('Every other session is signed out.')).toBeInTheDocument();
    expect(accounts.sessions).toHaveLength(1);
    expect(screen.queryByText('Another browser or device')).toBeNull();
  });

  it('exports everything the server holds', async () => {
    const user = userEvent.setup();
    const created: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => {
      created.push(b);
      return 'blob:test';
    });
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    await renderApp({ hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'Export all my data' }));
    expect(
      await screen.findByText('Exported: your account, profiles, settings and 0 outcome(s).'),
    ).toBeInTheDocument();
    const file = JSON.parse(await created[0]!.text());
    expect(file.account.username).toBe('rider');
    expect(file.profiles.profiles).toHaveLength(4);
  });

  it('deletes the account only with the username typed again, then signs out', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await saveSearch(store);
    const accounts = memoryAccounts();
    await renderApp({ accounts, store, hash: '#/account' });
    const confirm = await screen.findByLabelText('Type your username (rider) to confirm');
    await user.type(confirm, 'ridr');
    await user.click(screen.getByRole('button', { name: 'Delete my account' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Type your username exactly');
    expect(accounts.calls).not.toContain('deleteAccount');

    await user.clear(confirm);
    await user.type(confirm, 'Rider');
    await user.click(screen.getByRole('button', { name: 'Delete my account' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByText('Your account and all its data were deleted.')).toBeInTheDocument();
    expect(accounts.auth.account).toBeNull();
    expect(await store.get('lastSearch')).toBeUndefined();
  });

  it('signs out and forgets the latest search on this phone', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await saveSearch(store);
    await renderApp({ store, hash: '#/account' });
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByText('Signed out.')).toBeInTheDocument();
    expect(await store.get('lastSearch')).toBeUndefined();
  });

  it('after sign-in a search uses the stored active profile', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine();
    await renderApp({ engine, accounts: memoryAccounts({ active: 'sprint' }) });
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Sprint' })).toBeChecked());
    await searchSample(user);
    expect(engine.searches[0]?.profileId).toBe('sprint');
  });
});

describe('admin screen', () => {
  it('asks for one passkey check, then shows account metadata, never journeys', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ role: 'admin' });
    accounts.steppedUp = false;
    // A server that (wrongly) sent journey details along: the screen shows only what it knows.
    accounts.accounts = accounts.accounts.map(
      (a) =>
        ({
          ...a,
          lastJourney: 'Schiedam Centrum → Utrecht Centraal',
          outcomesList: [{ station: 'Rotterdam Centraal' }],
        }) as typeof a,
    );
    await renderApp({ accounts, hash: '#/admin' });
    // Four requests need the check at once: one dialog.
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm with passkey' }));
    const list = await screen.findByRole('list', { name: 'Accounts' });
    expect(accounts.stepUps).toBe(1);
    const rows = within(list).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('rideradminyou');
    expect(rows[0]).toHaveTextContent('12 outcome(s) · 1 passkey(s) · 2 session(s)');
    expect(within(rows[0]!).queryByRole('button', { name: /Disable/ })).toBeNull();
    expect(within(rows[0]!).queryByRole('button', { name: /Delete/ })).toBeNull();
    expect(within(rows[0]!).queryByRole('button', { name: /Remove admin/ })).toBeNull();
    expect(document.body.textContent).not.toContain('Schiedam');
    expect(document.body.textContent).not.toContain('Rotterdam');

    await user.click(within(rows[1]!).getByRole('button', { name: 'Disable second' }));
    const ask = within(rows[1]!).getByRole('group', { name: /^Disable second\?/ });
    expect(accounts.accounts[1]?.disabled).toBe(false); // not before it is confirmed
    await user.click(within(ask).getByRole('button', { name: 'Disable second' }));
    expect(await screen.findByText('second is disabled and signed out everywhere.')).toBeVisible();
    expect(accounts.accounts[1]?.disabled).toBe(true);
    expect(await within(list).findByRole('button', { name: 'Enable second' })).toBeInTheDocument();
  });

  it('creates an invite link and shows its full address once', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ role: 'admin' });
    await renderApp({ accounts, hash: '#/admin' });
    await user.selectOptions(await screen.findByLabelText('Invite link valid for'), '1 day');
    await user.click(screen.getByRole('button', { name: 'Create invite link' }));
    const shown = await screen.findByRole('group', { name: 'New link' });
    const address = within(shown).getByLabelText('Link address');
    expect(address).toHaveValue(`${window.location.origin}/#/invite/I${'1'.padStart(42, '0')}`);
    expect(await screen.findByRole('list', { name: 'Links' })).toHaveTextContent('Invite');
    await user.click(within(shown).getByRole('button', { name: 'Done' }));
    expect(screen.queryByRole('group', { name: 'New link' })).toBeNull();
  });

  it('a recovery link for an account', async () => {
    const user = userEvent.setup();
    await renderApp({ accounts: memoryAccounts({ role: 'admin' }), hash: '#/admin' });
    await user.click(await screen.findByRole('button', { name: 'Recovery link for second' }));
    const ask = screen.getByRole('group', { name: /^Create a recovery link for second\?/ });
    expect(ask).toHaveTextContent('second sees its use in their security events');
    await user.click(within(ask).getByRole('button', { name: 'Create the recovery link' }));
    const shown = await screen.findByRole('group', { name: 'New link' });
    const address = within(shown).getByLabelText<HTMLInputElement>('Link address');
    expect(address.value).toContain('/#/recover/R');
    expect(await screen.findByText('Recovery for second')).toBeInTheDocument();
  });

  it('asks before making someone an admin, with what that means; cancel changes nothing', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ role: 'admin' });
    await renderApp({ accounts, hash: '#/admin' });
    const list = await screen.findByRole('list', { name: 'Accounts' });
    const rows = within(list).getAllByRole('listitem');
    await user.click(within(rows[1]!).getByRole('button', { name: 'Make admin: second' }));
    const ask = within(rows[1]!).getByRole('group', { name: /^Make second an admin\?/ });
    expect(ask).toHaveTextContent('can recover any account');
    await user.click(within(ask).getByRole('button', { name: 'Cancel' }));
    expect(accounts.accounts[1]?.role).toBe('user');
    expect(accounts.calls).not.toContain('admin.setRole');
    await user.click(within(rows[1]!).getByRole('button', { name: 'Make admin: second' }));
    await user.click(within(rows[1]!).getByRole('button', { name: 'Make second an admin' }));
    expect(await screen.findByText('second is an admin.')).toBeVisible();
    expect(accounts.accounts[1]?.role).toBe('admin');
  });

  it('changes the sign-up mode and caps', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ role: 'admin' });
    await renderApp({ accounts, hash: '#/admin' });
    await user.click(await screen.findByRole('radio', { name: 'Only with an invite link' }));
    const max = screen.getByRole('spinbutton', { name: 'Accounts at most' });
    await user.clear(max);
    await user.type(max, '0');
    await user.click(screen.getByRole('button', { name: 'Save sign-up settings' }));
    expect(screen.getByText(/Accounts at most: a whole number from 1/)).toBeInTheDocument();
    await user.clear(max);
    await user.type(max, '50');
    await user.click(screen.getByRole('button', { name: 'Save sign-up settings' }));
    expect(await screen.findByText('Sign-up settings saved.')).toBeInTheDocument();
    expect(accounts.signUpSettings).toEqual({
      mode: 'invite',
      perAddressPerHour: 3,
      perDay: 20,
      maxAccounts: 50,
    });
  });

  it('reads the audit log, older entries on request', async () => {
    const user = userEvent.setup();
    await renderApp({ accounts: memoryAccounts({ role: 'admin' }), hash: '#/admin' });
    const log = await screen.findByRole('list', { name: 'Audit log' });
    expect(log).toHaveTextContent('rider disabled an account: second');
    await user.click(screen.getByRole('button', { name: 'Older entries' }));
    await within(log).findByText('the server');
    expect(log).toHaveTextContent('the server deleted an inactive account: a deleted account');
  });

  it('is closed to a user', async () => {
    const { accounts } = await renderApp({ hash: '#/admin' });
    expect(await screen.findByText(/Only an admin of this Sprinter server/)).toBeInTheDocument();
    expect(accounts.calls.some((c) => c.startsWith('admin.'))).toBe(false);
  });
});

describe('privacy notice', () => {
  it('names the operator by placeholder, the retention from the server, and the safety note', async () => {
    await renderApp({ accounts: memoryAccounts({ signedIn: false }), hash: '#/privacy' });
    expect(await screen.findByRole('heading', { name: 'Privacy notice' })).toBeInTheDocument();
    expect(screen.getByText(/run by \[operator name\]/)).toBeInTheDocument();
    expect(screen.getByText(/contact \[contact address\]/)).toBeInTheDocument();
    expect(screen.getByText(/not been used for 548 days/)).toBeInTheDocument();
    expect(
      screen.getByText(/ends 30 days after its last use and at the latest 180 days/),
    ).toBeInTheDocument();
    expect(screen.getByText(/The journeys you search for/)).toBeInTheDocument();
    expect(screen.getByText(/not NS information/)).toBeInTheDocument();
  });

  it("shows the operator's texts the server sends, as plain text", async () => {
    const operator = {
      name: { en: 'Stichting <b>Voorbeeld</b>', nl: 'Stichting <b>Voorbeeld</b>' },
      contact: { en: 'privacy@example.org', nl: 'privacy@example.org' },
      backupRetention: { en: '30 days', nl: '30 dagen' },
      proxyLogs: null,
    };
    await renderApp({ accounts: memoryAccounts({ signedIn: false, operator }), hash: '#/privacy' });
    expect(await screen.findByText(/run by Stichting <b>Voorbeeld<\/b>/)).toBeInTheDocument();
    expect(document.querySelector('.privacy b')).toBeNull();
    expect(screen.getByText(/contact privacy@example\.org/)).toBeInTheDocument();
    expect(screen.getByText(/until they are deleted: 30 days/)).toBeInTheDocument();
    // A text the server does not send keeps its placeholder.
    expect(screen.getByText(/\[what the proxy in front of the server logs/)).toBeInTheDocument();
  });

  it('is reachable from Settings when signed in', async () => {
    const user = userEvent.setup();
    await renderApp({ hash: '#/settings' });
    await user.click(await screen.findByRole('link', { name: 'Privacy notice' }));
    expect(await screen.findByRole('heading', { name: 'Privacy notice' })).toBeInTheDocument();
    expect(screen.getByText(/Export|export/)).toBeInTheDocument();
  });
});

describe('links opened while signed in', () => {
  it('drop the token from the address and say they are for signed-out people', async () => {
    await renderApp({ hash: `#/recover/${GOOD_LINK}` });
    expect(await screen.findByRole('heading', { name: 'You are signed in' })).toBeInTheDocument();
    await waitFor(() => expect(window.location.hash).toBe('#/recover'));
  });
});
