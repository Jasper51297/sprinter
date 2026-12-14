// Passkeys in a real browser: Chromium's virtual authenticator (CDP WebAuthn domain) holds the
// passkeys, with discoverable credentials and user verification, like a phone's. The stand-in
// server checks what a server checks before the signature: the challenge it issued, the origin,
// the ceremony type, and at sign-in the credential and user handle it registered.
import { randomBytes } from 'node:crypto';
import { expect, test, type CDPSession, type Page } from '@playwright/test';
import {
  ACCOUNT,
  appReady,
  COOKIE,
  expectCleanRequests,
  fakeServer,
  ORIGIN,
  SESSION,
  sessionCookie,
  TOKEN,
  watchCsp,
  type FakeServer,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

interface Credential {
  readonly id: string;
  readonly rawId: string;
  readonly type: string;
  readonly response: Record<string, string | null | string[] | undefined>;
}

interface ClientData {
  readonly type: string;
  readonly challenge: string;
  readonly origin: string;
}

const b64url = (bytes: Buffer): string => bytes.toString('base64url');

function clientData(credential: Credential): ClientData {
  const raw = credential.response['clientDataJSON'];
  return JSON.parse(Buffer.from(String(raw), 'base64url').toString('utf8')) as ClientData;
}

async function virtualAuthenticator(page: Page): Promise<{ cdp: CDPSession; id: string }> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('WebAuthn.enable');
  const { authenticatorId } = await cdp.send('WebAuthn.addVirtualAuthenticator', {
    options: {
      protocol: 'ctap2',
      transport: 'internal',
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
  return { cdp, id: authenticatorId };
}

/** The stand-in's passkey routes: sign-up, the claim and sign-in. */
function passkeyRoutes(server: FakeServer) {
  const flow = {
    userId: b64url(randomBytes(32)),
    challenge: '',
    credentialId: '',
    registrations: [] as { credential: Credential; label: string | null }[],
    signIns: [] as Credential[],
  };
  const signedIn = (status: number, body: unknown) => ({
    status,
    json: body,
    headers: { 'Set-Cookie': sessionCookie(SESSION) },
  });
  const state = {
    account: ACCOUNT,
    recoveryOnly: false,
    stepUpUntil: null,
    signUp: 'open',
    claimable: false,
    inactiveDays: 548,
    sessionIdleDays: 30,
    sessionMaxDays: 180,
  };
  server.extra = async (route, req) => {
    const key = `${req.method} ${req.path}`;
    switch (key) {
      case 'POST /api/auth/signup/options':
      case 'POST /api/auth/claim/options': {
        const { username } = req.body as { username: string };
        flow.challenge = b64url(randomBytes(32));
        await route.fulfill({
          json: {
            publicKey: {
              challenge: flow.challenge,
              rp: { id: 'localhost', name: 'Sprinter' },
              user: { id: flow.userId, name: username, displayName: username },
              pubKeyCredParams: [
                { type: 'public-key', alg: -7 },
                { type: 'public-key', alg: -257 },
              ],
              timeout: 300000,
              excludeCredentials: [],
              authenticatorSelection: {
                residentKey: 'required',
                requireResidentKey: true,
                userVerification: 'required',
              },
              attestation: 'none',
            },
          },
        });
        return true;
      }
      case 'POST /api/auth/signup/finish':
      case 'POST /api/auth/claim/finish': {
        const { credential, label } = req.body as { credential: Credential; label: string | null };
        const data = clientData(credential);
        expect(data).toMatchObject({
          type: 'webauthn.create',
          challenge: flow.challenge,
          origin: ORIGIN,
        });
        expect(typeof credential.response['attestationObject']).toBe('string');
        expect(credential.type).toBe('public-key');
        flow.credentialId = credential.rawId;
        flow.registrations.push({ credential, label });
        server.auth = { ...server.auth, claimable: false, signUp: 'open' };
        const codes = Array.from({ length: 8 }, (_, i) => `e2e0-code-000${i}`);
        await route.fulfill(signedIn(201, { state, recoveryCodes: codes }));
        return true;
      }
      case 'POST /api/auth/signin/options':
        flow.challenge = b64url(randomBytes(32));
        await route.fulfill({
          json: {
            publicKey: {
              challenge: flow.challenge,
              rpId: 'localhost',
              allowCredentials: [],
              userVerification: 'required',
              timeout: 300000,
            },
          },
        });
        return true;
      case 'POST /api/auth/signin/finish': {
        const { credential } = req.body as { credential: Credential };
        expect(clientData(credential)).toMatchObject({
          type: 'webauthn.get',
          challenge: flow.challenge,
          origin: ORIGIN,
        });
        expect(credential.rawId).toBe(flow.credentialId);
        expect(credential.response['userHandle']).toBe(flow.userId);
        expect(typeof credential.response['signature']).toBe('string');
        expect(typeof credential.response['authenticatorData']).toBe('string');
        flow.signIns.push(credential);
        await route.fulfill(signedIn(200, state));
        return true;
      }
      default:
        return false;
    }
  };
  return flow;
}

async function sessionCookieInBrowser(page: Page) {
  return (await page.context().cookies(ORIGIN)).find((c) => c.name === COOKIE);
}

test('sign up with a passkey, sign out, and sign in again without a username', async ({ page }) => {
  const csp = watchCsp(page);
  const server = await fakeServer(page, undefined, { signedIn: false });
  const flow = passkeyRoutes(server);
  const { cdp, id } = await virtualAuthenticator(page);
  await page.goto('/');

  await page.getByRole('link', { name: 'Create an account' }).click();
  await page.getByLabel('Username').fill('rider');
  await page.getByLabel('Passkey name (optional)').fill('Test phone');
  await page.getByRole('checkbox', { name: /I have read the privacy notice/ }).check();
  await page.getByRole('button', { name: 'Create account with a passkey' }).click();

  await expect(page.getByRole('heading', { name: 'Your account is ready' })).toBeVisible();
  await expect(
    page.getByRole('list', { name: 'Recovery codes' }).getByRole('listitem'),
  ).toHaveCount(8);
  expect(flow.registrations.map((r) => r.label)).toEqual(['Test phone']);
  // The authenticator holds one discoverable passkey for this site, for the server's user handle.
  const { credentials } = await cdp.send('WebAuthn.getCredentials', { authenticatorId: id });
  expect(credentials).toHaveLength(1);
  const [held] = credentials;
  expect(held).toMatchObject({ isResidentCredential: true, rpId: 'localhost' });
  expect(Buffer.from(held?.userHandle ?? '', 'base64').toString('base64url')).toBe(flow.userId);

  await page.getByRole('button', { name: 'I saved them' }).click();
  await appReady(page);
  // The session is an HttpOnly cookie: in the browser, out of the app's reach.
  expect(await sessionCookieInBrowser(page)).toMatchObject({
    httpOnly: true,
    secure: true,
    sameSite: 'Strict',
  });
  expect(await page.evaluate(() => document.cookie)).toBe('');

  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('link', { name: /^Account:/ }).click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByText('Signed out.')).toBeVisible();
  expect(await sessionCookieInBrowser(page)).toBeUndefined();

  await page.getByRole('button', { name: 'Sign in with a passkey' }).click();
  await appReady(page);
  expect(flow.signIns).toHaveLength(1);
  expect(await sessionCookieInBrowser(page)).toBeDefined();

  expectCleanRequests(server.requests);
  for (const r of server.requests) {
    expect(r.path).not.toContain('rider');
  }
  expect(csp).toEqual([]);
});

test('the claim: the device token left on the phone creates the admin account, then is deleted', async ({
  page,
}) => {
  const server = await fakeServer(page, undefined, { signedIn: false });
  server.auth = { ...server.auth, signUp: 'unavailable', claimable: true };
  const flow = passkeyRoutes(server);
  await virtualAuthenticator(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Create your admin account' })).toBeVisible();

  // As the single-user app left it: the device token in IndexedDB.
  const kv = async (op: 'put' | 'get', value?: string): Promise<unknown> =>
    page.evaluate(
      ([operation, token]) =>
        new Promise<unknown>((resolve, reject) => {
          const open = indexedDB.open('sprinter');
          open.onerror = () => reject(open.error);
          open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction('kv', operation === 'put' ? 'readwrite' : 'readonly');
            const req =
              operation === 'put'
                ? tx.objectStore('kv').put(token, 'deviceToken')
                : tx.objectStore('kv').get('deviceToken');
            tx.oncomplete = () => {
              db.close();
              resolve(req.result);
            };
            tx.onerror = () => reject(tx.error);
          };
        }),
      [op, value] as const,
    );
  await kv('put', TOKEN);
  await page.reload();

  await expect(page.getByText(/This phone holds the device token/)).toBeVisible();
  await page.getByLabel('Username').fill('owner1');
  await page.getByRole('checkbox', { name: /I have read the privacy notice/ }).check();
  await page.getByRole('button', { name: 'Create admin account with a passkey' }).click();
  await expect(page.getByRole('heading', { name: 'Your account is ready' })).toBeVisible();

  const claims = server.requests.filter((r) => r.path.startsWith('/api/auth/claim/'));
  expect(claims.map((r) => r.headers['authorization'])).toEqual([
    `Bearer ${TOKEN}`,
    `Bearer ${TOKEN}`,
  ]);
  expect(flow.registrations).toHaveLength(1);
  expect(await kv('get')).toBeUndefined();
  await page.getByRole('button', { name: 'I saved them' }).click();
  await appReady(page);
  expectCleanRequests(server.requests);
});

test('another tab signs in with another account: this tab switches to it', async ({ page }) => {
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await expect(page.getByTestId('whoami')).toHaveText('Signed in as rider');
  // The other tab's sign-in replaced the shared session cookie's account.
  server.account = { ...server.account, id: 'acct0002bobbobbobbobbobb', username: 'bob' };
  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByTestId('whoami')).toHaveText('Signed in as bob');
  const refused = server.requests.filter((r) => r.headers['x-sprinter-account'] === ACCOUNT.id);
  expect(refused.length).toBeGreaterThan(0);
  const last = refused.at(-1);
  const afterSwitch =
    last === undefined ? [] : server.requests.slice(server.requests.indexOf(last) + 1);
  expect(
    afterSwitch.some((r) => r.headers['x-sprinter-account'] === 'acct0002bobbobbobbobbobb'),
  ).toBe(true);
  expectCleanRequests(server.requests);
});

test("a recovery link's token leaves the address before the app asks anything", async ({
  page,
}) => {
  const server = await fakeServer(page, undefined, { signedIn: false });
  const token = 'R'.repeat(43);
  await page.goto(`/#/recover/${token}.`);
  await expect(page.getByRole('button', { name: 'Use this recovery link' })).toBeVisible();
  expect(new URL(page.url()).hash).toBe('#/recover');
  expect(server.requests.every((r) => !JSON.stringify(r).includes(token))).toBe(true);
  // The entry was replaced, not pushed: going back leaves the app instead of finding the token.
  await page.goBack();
  expect(page.url()).toBe('about:blank');
});
