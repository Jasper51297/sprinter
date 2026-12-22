// @vitest-environment node
import type { AuthState } from '@sprinter/contracts';
import { describe, expect, it, vi } from 'vitest';
import { DEFAULT_PROFILES, PROFILE_ORDER } from '../domain/profiles.ts';
import { createHttp } from './http.ts';
import type { Passkeys } from './passkey.ts';
import { createRemoteAccount, createRemoteAdmin } from './remote-account.ts';

const ID = 'abcdefghijklmnop0001';
const ACCOUNT = {
  id: ID,
  username: 'rider',
  role: 'user',
  createdAt: 1_797_000_000,
  lastSeenAt: 1_797_206_400,
} as const;
const STATE: AuthState = {
  account: ACCOUNT,
  recoveryOnly: false,
  stepUpUntil: 1_797_231_600,
  signUp: 'open',
  claimable: false,
  inactiveDays: 548,
  sessionIdleDays: 30,
  sessionMaxDays: 180,
  auditDays: 365,
  operator: { name: null, contact: null, backupRetention: null, proxyLogs: null },
};
const SIGNED_OUT: AuthState = { ...STATE, account: null, stepUpUntil: null };
const CODES = Array.from({ length: 8 }, (_, i) => `code-${i}`);
const OPTIONS = { publicKey: { challenge: 'AQID', rp: { id: 'localhost', name: 'Sprinter' } } };
const CREDENTIAL = { id: 'cred', rawId: 'cred', type: 'public-key', response: {} };
const PROFILES = { profiles: PROFILE_ORDER.map((id) => DEFAULT_PROFILES[id]), active: 'running' };
const PASSKEY = { id: ID, label: 'Phone', createdAt: 1, lastUsedAt: null, synced: true };
const ADMIN_ACCOUNT = {
  ...ACCOUNT,
  disabled: true,
  outcomes: 2,
  passkeys: 1,
  sessions: 0,
};
const LINK = { id: ID, kind: 'invite', token: 'T'.repeat(43), expiresAt: 5 };
const SIGN_UP = { mode: 'invite', perAddressPerHour: 3, perDay: 20, maxAccounts: 200 };
const SIGN_UP_VIEW = {
  ...SIGN_UP,
  accounts: 4,
  createdLastDay: 1,
  perDayHitAt: null,
  maxAccountsHitAt: 1_797_000_000,
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const empty = (): Response => new Response(null, { status: 204 });

function serverWith(replies: Response[], account: string | null = null) {
  const calls: { method: string; url: string; headers: Headers; body: unknown }[] = [];
  const fetchMock = vi.fn((url: RequestInfo | URL, init?: RequestInit) => {
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
    calls.push({
      method: init?.method ?? 'GET',
      url: String(url),
      headers: new Headers(init?.headers),
      body,
    });
    const reply = replies.shift();
    return reply === undefined ? Promise.reject(new Error('no reply')) : Promise.resolve(reply);
  });
  const http = createHttp({
    fetch: fetchMock as unknown as typeof fetch,
    online: () => true,
    account: () => account,
  });
  const passkeys: Passkeys & { created: unknown[]; used: unknown[] } = {
    created: [],
    used: [],
    supported: () => true,
    async create(publicKey) {
      passkeys.created.push(publicKey);
      return CREDENTIAL;
    },
    async get(publicKey) {
      passkeys.used.push(publicKey);
      return CREDENTIAL;
    },
  };
  return {
    account: createRemoteAccount(http, passkeys),
    admin: createRemoteAdmin(http),
    calls,
    passkeys,
    fetchMock,
  };
}

describe('remote account: passkey ceremonies', () => {
  it('signs up: options, the passkey dialog, then the credential and its name', async () => {
    const { account, calls, passkeys } = serverWith([
      json(OPTIONS),
      json({ state: STATE, recoveryCodes: CODES }, 201),
    ]);
    const result = await account.signUp({ username: 'Rider', label: 'Phone' }, null);
    expect(result).toEqual({ state: STATE, recoveryCodes: CODES });
    expect(calls.map((c) => [c.method, c.url])).toEqual([
      ['POST', '/api/auth/signup/options'],
      ['POST', '/api/auth/signup/finish'],
    ]);
    expect(calls[0]!.body).toEqual({ username: 'Rider', acceptPrivacy: true });
    expect(calls[1]!.body).toEqual({ credential: CREDENTIAL, label: 'Phone' });
    expect(passkeys.created).toEqual([OPTIONS.publicKey]);
    for (const c of calls) {
      expect(c.headers.get('Content-Type')).toBe('application/json');
      expect(c.headers.get('Authorization')).toBeNull();
    }
  });

  it('sends an invite token in the body, never in the URL', async () => {
    const { account, calls } = serverWith([
      json(OPTIONS),
      json({ state: STATE, recoveryCodes: CODES }, 201),
    ]);
    await account.signUp({ username: 'rider', label: null }, 'I'.repeat(43));
    expect(calls[0]!.body).toEqual({
      username: 'rider',
      acceptPrivacy: true,
      invite: 'I'.repeat(43),
    });
    expect(calls.every((c) => !c.url.includes('III'))).toBe(true);
  });

  it('signs in without a username; a POST without a body still declares JSON', async () => {
    const { account, calls, passkeys } = serverWith([json(OPTIONS), json(STATE)]);
    expect(await account.signIn()).toEqual(STATE);
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['POST', '/api/auth/signin/options', undefined],
      ['POST', '/api/auth/signin/finish', { credential: CREDENTIAL }],
    ]);
    expect(calls[0]!.headers.get('Content-Type')).toBe('application/json');
    expect(passkeys.used).toEqual([OPTIONS.publicKey]);
  });

  it('steps up and adds a passkey', async () => {
    const { account, calls } = serverWith([
      json(OPTIONS),
      json(STATE),
      json(OPTIONS),
      json(PASSKEY, 201),
    ]);
    expect(await account.stepUp()).toEqual(STATE);
    expect(await account.addPasskey('Laptop')).toEqual(PASSKEY);
    expect(calls.map((c) => c.url)).toEqual([
      '/api/auth/step-up/options',
      '/api/auth/step-up/finish',
      '/api/account/passkeys/options',
      '/api/account/passkeys/finish',
    ]);
    expect(calls[3]!.body).toEqual({ credential: CREDENTIAL, label: 'Laptop' });
  });

  it('nothing reaches the server when the passkey dialog fails', async () => {
    const { account, calls, passkeys } = serverWith([json(OPTIONS)]);
    passkeys.create = () => Promise.reject(new Error('cancelled'));
    await expect(account.signUp({ username: 'rider', label: null }, null)).rejects.toThrow();
    expect(calls).toHaveLength(1);
  });

  it('refuses options without a publicKey', async () => {
    const { account } = serverWith([json({})]);
    await expect(account.signIn()).rejects.toMatchObject({ kind: 'bad-response' });
  });
});

describe('remote account: the claim', () => {
  it('sends the device token as a bearer token, on the two claim requests only', async () => {
    const { account, calls } = serverWith([
      json(OPTIONS),
      json({ state: STATE, recoveryCodes: CODES }, 201),
      json(STATE),
    ]);
    const running = { ...DEFAULT_PROFILES.running, flatPaceMps: 4 };
    await account.claim(
      'device-token-0123456789',
      { username: 'admin1', label: null },
      { profiles: [running], activeProfile: 'sprint' },
    );
    await account.state();
    expect(calls.map((c) => [c.url, c.headers.get('Authorization')])).toEqual([
      ['/api/auth/claim/options', 'Bearer device-token-0123456789'],
      ['/api/auth/claim/finish', 'Bearer device-token-0123456789'],
      ['/api/auth/state', null],
    ]);
    expect(calls[0]!.body).toEqual({ username: 'admin1', acceptPrivacy: true });
    expect(calls[1]!.body).toEqual({
      credential: CREDENTIAL,
      label: null,
      profiles: [running],
      activeProfile: 'sprint',
    });
  });

  it('a refused device token is claim-refused (not "signed out"); a lockout says so', async () => {
    const phone = { profiles: [], activeProfile: null };
    const refused = serverWith([json({ detail: 'unauthorised', code: 'claim-refused' }, 401)]);
    await expect(
      refused.account.claim('wrong-token-0123456789', { username: 'admin1', label: null }, phone),
    ).rejects.toMatchObject({
      kind: 'refused',
      code: 'claim-refused',
      message: 'Your Sprinter server refused this device token.',
    });
    const locked = serverWith([
      new Response(JSON.stringify({ detail: 'too many', code: 'too-many-attempts' }), {
        status: 429,
        headers: { 'Retry-After': '900' },
      }),
    ]);
    await expect(
      locked.account.claim('wrong-token-0123456789', { username: 'admin1', label: null }, phone),
    ).rejects.toMatchObject({
      kind: 'locked-out',
      message: 'Too many failed attempts: try again in 15 min.',
    });
  });
});

describe('remote account: the account itself', () => {
  it('reads the auth state and refuses one of the wrong shape', async () => {
    const { account } = serverWith([json(SIGNED_OUT), json({ ...STATE, signUp: 'maybe' })]);
    expect(await account.state()).toEqual(SIGNED_OUT);
    await expect(account.state()).rejects.toMatchObject({ kind: 'bad-response' });
  });

  it('recovers with a code or a link, in POST bodies', async () => {
    const { account, calls } = serverWith([json(STATE), json(STATE)]);
    await account.recover('rider', 'abcd-efgh');
    await account.recoverWithLink('R'.repeat(43));
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['POST', '/api/auth/recover', { username: 'rider', code: 'abcd-efgh' }],
      ['POST', '/api/auth/recover/link', { token: 'R'.repeat(43) }],
    ]);
  });

  it('manages passkeys and sessions; every DELETE declares JSON and has no body', async () => {
    const { account, calls } = serverWith([
      json([PASSKEY]),
      json({ ...PASSKEY, label: 'Work' }),
      empty(),
      json([]),
      empty(),
      empty(),
      empty(),
    ]);
    expect(await account.passkeys()).toEqual([PASSKEY]);
    expect((await account.renamePasskey(ID, 'Work')).label).toBe('Work');
    await account.removePasskey(ID);
    expect(await account.sessions()).toEqual([]);
    await account.endSession(ID);
    await account.signOutOthers();
    await account.signOut();
    expect(calls.map((c) => [c.method, c.url])).toEqual([
      ['GET', '/api/account/passkeys'],
      ['PATCH', `/api/account/passkeys/${ID}`],
      ['DELETE', `/api/account/passkeys/${ID}`],
      ['GET', '/api/account/sessions'],
      ['DELETE', `/api/account/sessions/${ID}`],
      ['POST', '/api/account/sessions/sign-out-others'],
      ['POST', '/api/auth/signout'],
    ]);
    for (const c of calls.filter((x) => x.method !== 'GET')) {
      expect(c.headers.get('Content-Type')).toBe('application/json');
    }
    expect(calls[2]!.body).toBeUndefined();
    expect(calls[1]!.body).toEqual({ label: 'Work' });
  });

  it('never puts anything but a server id in a URL', async () => {
    const { account, admin, fetchMock } = serverWith([]);
    await expect(account.removePasskey('../profiles')).rejects.toMatchObject({ kind: 'not-found' });
    await expect(account.endSession('short')).rejects.toMatchObject({ kind: 'not-found' });
    await expect(admin.deleteAccount('a/b')).rejects.toMatchObject({ kind: 'not-found' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('new recovery codes, export, and deletion with the username typed again', async () => {
    const exported = { account: ACCOUNT, outcomes: [], formatVersion: 1 };
    const { account, calls } = serverWith([json({ codes: CODES }), json(exported), empty()]);
    expect(await account.newRecoveryCodes()).toEqual(CODES);
    expect(await account.exportAll()).toEqual(exported);
    await account.deleteAccount('rider');
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['POST', '/api/account/recovery-codes', undefined],
      ['GET', '/api/account/export', undefined],
      ['POST', '/api/account/delete', { confirmUsername: 'rider' }],
    ]);
  });

  it('reads and writes the profiles', async () => {
    const { account, calls } = serverWith([json(PROFILES), json(PROFILES), json(PROFILES)]);
    await account.profiles();
    await account.saveProfiles(PROFILES.profiles);
    await account.setActiveProfile('sprint');
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['GET', '/api/profiles', undefined],
      ['PUT', '/api/profiles', { profiles: PROFILES.profiles }],
      ['PUT', '/api/profiles/active', { active: 'sprint' }],
    ]);
  });

  it('refuses answers of the wrong shape', async () => {
    const { account } = serverWith([
      json([{ id: 1 }]),
      json({ codes: [1] }),
      json({ profiles: 'x', active: 'running' }),
      json({ state: STATE, recoveryCodes: 'x' }),
    ]);
    await expect(account.passkeys()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(account.newRecoveryCodes()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(account.profiles()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(
      account.claim(
        'device-token-0123456789',
        { username: 'a1b', label: null },
        {
          profiles: [],
          activeProfile: null,
        },
      ),
    ).rejects.toMatchObject({ kind: 'bad-response' });
  });
});

describe('remote account: which requests name the expected account', () => {
  it('the public auth requests name none; the others name the signed-in account', async () => {
    const { account, calls } = serverWith(
      [json(STATE), json(OPTIONS), json(STATE), json(STATE), json([PASSKEY]), empty()],
      ID,
    );
    await account.state();
    await account.signIn();
    await account.recover('rider', 'abcd-efgh');
    await account.passkeys();
    await account.signOut();
    expect(calls.map((c) => [c.url, c.headers.get('X-Sprinter-Account')])).toEqual([
      ['/api/auth/state', null],
      ['/api/auth/signin/options', null],
      ['/api/auth/signin/finish', null],
      ['/api/auth/recover', null],
      ['/api/account/passkeys', ID],
      ['/api/auth/signout', ID],
    ]);
  });
});

describe('remote account: security events', () => {
  it('reads them newest first, older ones by entry number', async () => {
    const page = {
      entries: [{ id: 5, at: 1, action: 'recovery.link-used', actor: 'you' }],
      nextBefore: 5,
    };
    const { account, calls } = serverWith([json(page), json({ entries: [], nextBefore: null })]);
    expect(await account.events(null)).toEqual(page);
    await account.events(5);
    expect(calls.map((c) => c.url)).toEqual([
      '/api/account/events',
      '/api/account/events?before=5',
    ]);
  });

  it('refuses events of the wrong shape (an unknown actor, a missing action)', async () => {
    const { account } = serverWith([
      json({ entries: [{ id: 1, at: 1, action: 'x', actor: 'mallory' }], nextBefore: null }),
      json({ entries: [{ id: 1, at: 1, actor: 'you' }], nextBefore: null }),
    ]);
    await expect(account.events(null)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(account.events(null)).rejects.toMatchObject({ kind: 'bad-response' });
  });
});

describe('remote admin', () => {
  it('calls the admin routes with ids in the path and changes in the body', async () => {
    const { admin, calls } = serverWith([
      json({ accounts: [ADMIN_ACCOUNT] }),
      json(ADMIN_ACCOUNT),
      json({ ...ADMIN_ACCOUNT, role: 'admin' }),
      empty(),
      json({ ...LINK, kind: 'recovery' }, 201),
      json(LINK, 201),
      json({ links: [] }),
      empty(),
      json(SIGN_UP_VIEW),
      json(SIGN_UP_VIEW),
      json({ accounts: 2 }),
      json({ entries: [], nextBefore: null }),
      json({ entries: [], nextBefore: null }),
    ]);
    expect(await admin.accounts()).toEqual([ADMIN_ACCOUNT]);
    await admin.setDisabled(ID, true);
    await admin.setRole(ID, 'admin');
    await admin.deleteAccount(ID);
    expect((await admin.recoveryLink(ID)).kind).toBe('recovery');
    expect(await admin.invite(48)).toEqual(LINK);
    expect(await admin.links()).toEqual([]);
    await admin.revokeLink(ID);
    expect(await admin.signUpSettings()).toEqual(SIGN_UP_VIEW);
    await admin.setSignUpSettings({ ...SIGN_UP, mode: 'invite' });
    const bulk = { action: 'disable', createdFrom: 1, createdTo: 2 } as const;
    expect(await admin.bulk(bulk)).toEqual({ accounts: 2 });
    await admin.audit(null);
    await admin.audit(17);
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['GET', '/api/admin/accounts', undefined],
      ['PUT', `/api/admin/accounts/${ID}/disabled`, { disabled: true }],
      ['PUT', `/api/admin/accounts/${ID}/role`, { role: 'admin' }],
      ['DELETE', `/api/admin/accounts/${ID}`, undefined],
      ['POST', `/api/admin/accounts/${ID}/recovery-link`, undefined],
      ['POST', '/api/admin/invites', { validHours: 48 }],
      ['GET', '/api/admin/links', undefined],
      ['DELETE', `/api/admin/links/${ID}`, undefined],
      ['GET', '/api/admin/sign-up', undefined],
      ['PUT', '/api/admin/sign-up', SIGN_UP],
      ['POST', '/api/admin/accounts/bulk', { action: 'disable', createdFrom: 1, createdTo: 2 }],
      ['GET', '/api/admin/audit', undefined],
      ['GET', '/api/admin/audit?before=17', undefined],
    ]);
    for (const c of calls.filter((x) => x.method !== 'GET')) {
      expect(c.headers.get('Content-Type')).toBe('application/json');
    }
  });

  it('refuses names that are not text, and link tokens without the server shape', async () => {
    const entry = { id: 1, at: 1, action: 'account.disabled', actorId: null, targetId: null };
    const link = { id: ID, kind: 'invite', createdAt: 1, expiresAt: 2, usedAt: null };
    const { admin } = serverWith([
      json({ entries: [{ ...entry, actor: { html: '<b>' }, target: null }], nextBefore: null }),
      json({ entries: [{ ...entry, actor: null, target: 7 }], nextBefore: null }),
      json({ links: [{ ...link, accountId: null, username: ['x'] }] }),
      json({ ...LINK, token: 'short' }, 201),
      json({ ...LINK, token: `${'T'.repeat(43)}/../x` }, 201),
    ]);
    await expect(admin.audit(null)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.audit(null)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.links()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.invite(24)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.invite(24)).rejects.toMatchObject({ kind: 'bad-response' });
  });

  it('refuses answers of the wrong shape', async () => {
    const { admin } = serverWith([
      json({ accounts: [{ id: ID }] }),
      json({ links: [{ kind: 'other' }] }),
      json({ mode: 'sometimes' }),
      json({ entries: [{ id: 'x' }], nextBefore: null }),
      json({ id: ID, kind: 'invite' }),
    ]);
    await expect(admin.accounts()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.links()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.signUpSettings()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.audit(null)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(admin.invite(24)).rejects.toMatchObject({ kind: 'bad-response' });
  });
});
