/**
 * `AccountApi` and `AdminApi` over the server's API (decisions D17–D20).
 *
 * A passkey ceremony is three steps in one call: the server's options (`…/options`), the
 * browser's passkey dialog (`passkey.ts`), and the credential back to the server
 * (`…/finish`). The session cookie the server sets with its answer is the browser's business;
 * nothing here reads or keeps it.
 *
 * - The claim's two requests carry the device token as a bearer token; no other request does.
 * - The public auth requests (auth state, sign-up, sign-in, recovery, the claim) name no
 *   account (`named: false`); every other request names the one this tab is signed in with.
 *   A refused token there is `refused` (not `signed-out`: nobody was signed in).
 * - Ids in URLs (passkeys, sessions, accounts, links) are random server ids, checked against
 *   the server's pattern before sending. Usernames, codes, tokens and journeys travel in POST
 *   bodies only. The audit page's `before` query value is an entry number.
 * - Each answer's shape is checked before the screens see it (`bad-response` otherwise),
 *   including every text the screens show (usernames, labels, link tokens).
 */
import type {
  AccountSettings,
  FavouritesView,
  AccountEventsPage,
  AccountExport,
  AdminAccount,
  AuditPage,
  AuthState,
  BulkResult,
  LinkCreated,
  LinkView,
  PasskeyView,
  ProfilesView,
  SessionView,
  SignUpResult,
  SignUpView,
} from '@sprinter/contracts';
import { t } from '../i18n/index.ts';
import { LINK_TOKEN } from '../link.ts';
import type { AccountApi, AdminApi } from './api.ts';
import { ApiFailure, type Http } from './http.ts';
import type { Passkeys, WebAuthnJson } from './passkey.ts';
import { badResponse, isObject } from './remote-engine.ts';

/** The server's pattern for the random ids of accounts, passkeys, sessions and links. */
const PUBLIC_ID = /^[A-Za-z0-9_-]{16,64}$/;

function idPath(prefix: string, id: string, suffix = ''): string {
  if (!PUBLIC_ID.test(id)) {
    throw new ApiFailure('not-found', () => t('error.notFound'));
  }
  return `${prefix}/${encodeURIComponent(id)}${suffix}`;
}

function check<T>(ok: (v: unknown) => boolean): (v: unknown) => T {
  return (v) => {
    if (!ok(v)) {
      throw badResponse();
    }
    return v as T;
  };
}

const isNum = (v: unknown): boolean => typeof v === 'number' && Number.isFinite(v);
const isStr = (v: unknown): boolean => typeof v === 'string';
const isNumOrNull = (v: unknown): boolean => v === null || isNum(v);
const isStrOrNull = (v: unknown): boolean => v === null || isStr(v);

const isAccountView = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  isStr(v['username']) &&
  (v['role'] === 'user' || v['role'] === 'admin') &&
  isNum(v['createdAt']) &&
  isNum(v['lastSeenAt']);

export const checkAuthState = check<AuthState>(
  (v) =>
    isObject(v) &&
    (v['account'] === null || isAccountView(v['account'])) &&
    typeof v['recoveryOnly'] === 'boolean' &&
    isNumOrNull(v['stepUpUntil']) &&
    ['open', 'invite', 'closed', 'unavailable'].includes(v['signUp'] as string) &&
    typeof v['claimable'] === 'boolean' &&
    isNum(v['inactiveDays']) &&
    isNum(v['sessionIdleDays']) &&
    isNum(v['sessionMaxDays']),
);

const checkSignUpResult = check<SignUpResult>(
  (v) =>
    isObject(v) &&
    Array.isArray(v['recoveryCodes']) &&
    v['recoveryCodes'].every(isStr) &&
    (() => {
      try {
        checkAuthState(v['state']);
        return true;
      } catch {
        return false;
      }
    })(),
);

const isPasskey = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  isStr(v['label']) &&
  isNum(v['createdAt']) &&
  isNumOrNull(v['lastUsedAt']) &&
  typeof v['synced'] === 'boolean';

const isSession = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  isNum(v['createdAt']) &&
  isNum(v['lastUsedAt']) &&
  isNum(v['expiresAt']) &&
  typeof v['current'] === 'boolean' &&
  typeof v['recoveryOnly'] === 'boolean';

const isProfile = (v: unknown): boolean => isObject(v) && isStr(v['id']) && isStr(v['label']);

const isFavourite = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['fromId']) &&
  isStr(v['toId']) &&
  (v['label'] === null || isStr(v['label'])) &&
  typeof v['available'] === 'boolean';

export const checkFavouritesView = check<FavouritesView>(
  (v) => isObject(v) && Array.isArray(v['favourites']) && v['favourites'].every(isFavourite),
);

export const checkAccountSettings = check<AccountSettings>(
  (v) =>
    isObject(v) &&
    typeof v['onboarded'] === 'boolean' &&
    (v['excludedModes'] === undefined ||
      (Array.isArray(v['excludedModes']) && v['excludedModes'].every(isStr))),
);

export const checkProfilesView = check<ProfilesView>(
  (v) =>
    isObject(v) &&
    Array.isArray(v['profiles']) &&
    v['profiles'].every(isProfile) &&
    isStr(v['active']),
);

const isAdminAccount = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  isStr(v['username']) &&
  (v['role'] === 'user' || v['role'] === 'admin') &&
  isNum(v['createdAt']) &&
  isNum(v['lastSeenAt']) &&
  typeof v['disabled'] === 'boolean' &&
  isNum(v['outcomes']) &&
  isNum(v['passkeys']) &&
  isNum(v['sessions']);

const isLinkCreated = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  (v['kind'] === 'invite' || v['kind'] === 'recovery') &&
  typeof v['token'] === 'string' &&
  LINK_TOKEN.test(v['token']) &&
  isNum(v['expiresAt']);

const isLink = (v: unknown): boolean =>
  isObject(v) &&
  isStr(v['id']) &&
  (v['kind'] === 'invite' || v['kind'] === 'recovery') &&
  isStrOrNull(v['accountId']) &&
  isStrOrNull(v['username']) &&
  isNum(v['createdAt']) &&
  isNum(v['expiresAt']) &&
  isNumOrNull(v['usedAt']);

const isSignUpView = (v: unknown): boolean =>
  isObject(v) &&
  ['open', 'invite', 'closed'].includes(v['mode'] as string) &&
  isNum(v['perAddressPerHour']) &&
  isNum(v['perDay']) &&
  isNum(v['maxAccounts']) &&
  isNum(v['accounts']) &&
  isNum(v['createdLastDay']) &&
  isNumOrNull(v['perDayHitAt']) &&
  isNumOrNull(v['maxAccountsHitAt']);

const isAuditEntry = (e: unknown): boolean =>
  isObject(e) &&
  isNum(e['id']) &&
  isNum(e['at']) &&
  isStr(e['action']) &&
  isStrOrNull(e['actorId']) &&
  isStrOrNull(e['actor']) &&
  isStrOrNull(e['targetId']) &&
  isStrOrNull(e['target']);

const isAuditPage = (v: unknown): boolean =>
  isObject(v) &&
  Array.isArray(v['entries']) &&
  v['entries'].every(isAuditEntry) &&
  isNumOrNull(v['nextBefore']);

const ACTORS: readonly unknown[] = ['you', 'admin', 'system'];

const isEventPage = (v: unknown): boolean =>
  isObject(v) &&
  Array.isArray(v['entries']) &&
  v['entries'].every(
    (e) =>
      isObject(e) &&
      isNum(e['id']) &&
      isNum(e['at']) &&
      isStr(e['action']) &&
      ACTORS.includes(e['actor']),
  ) &&
  isNumOrNull(v['nextBefore']);

/** The WebAuthn options inside a `PasskeyOptions` answer. */
function publicKeyOf(v: unknown): WebAuthnJson {
  if (!isObject(v) || !isObject(v['publicKey'])) {
    throw badResponse();
  }
  return v['publicKey'] as WebAuthnJson;
}

export function createRemoteAccount(http: Http, passkeys: Passkeys): AccountApi {
  return {
    state: async () => checkAuthState(await http.call('GET', '/api/auth/state', { named: false })),

    async signUp(account, invite) {
      const options = await http.call('POST', '/api/auth/signup/options', {
        named: false,
        json: {
          username: account.username,
          acceptPrivacy: true,
          ...(invite === null ? {} : { invite }),
        },
      });
      const credential = await passkeys.create(publicKeyOf(options));
      return checkSignUpResult(
        await http.call('POST', '/api/auth/signup/finish', {
          named: false,
          json: { credential, label: account.label },
        }),
      );
    },

    async signIn() {
      const options = await http.call('POST', '/api/auth/signin/options', { named: false });
      const credential = await passkeys.get(publicKeyOf(options));
      return checkAuthState(
        await http.call('POST', '/api/auth/signin/finish', { named: false, json: { credential } }),
      );
    },

    recover: async (username, code) =>
      checkAuthState(
        await http.call('POST', '/api/auth/recover', { named: false, json: { username, code } }),
      ),

    recoverWithLink: async (token) =>
      checkAuthState(
        await http.call('POST', '/api/auth/recover/link', { named: false, json: { token } }),
      ),

    async claim(deviceToken, account, phone) {
      const options = await http.call('POST', '/api/auth/claim/options', {
        json: { username: account.username, acceptPrivacy: true },
        bearer: deviceToken,
        named: false,
      });
      const credential = await passkeys.create(publicKeyOf(options));
      return checkSignUpResult(
        await http.call('POST', '/api/auth/claim/finish', {
          json: {
            credential,
            label: account.label,
            profiles: phone.profiles,
            activeProfile: phone.activeProfile,
          },
          bearer: deviceToken,
          named: false,
        }),
      );
    },

    async stepUp() {
      const options = await http.call('POST', '/api/auth/step-up/options');
      const credential = await passkeys.get(publicKeyOf(options));
      return checkAuthState(
        await http.call('POST', '/api/auth/step-up/finish', { json: { credential } }),
      );
    },

    async signOut() {
      await http.call('POST', '/api/auth/signout');
    },

    async passkeys() {
      const v = await http.call('GET', '/api/account/passkeys');
      return check<PasskeyView[]>((x) => Array.isArray(x) && x.every(isPasskey))(v);
    },

    async addPasskey(label) {
      const options = await http.call('POST', '/api/account/passkeys/options');
      const credential = await passkeys.create(publicKeyOf(options));
      return check<PasskeyView>(isPasskey)(
        await http.call('POST', '/api/account/passkeys/finish', { json: { credential, label } }),
      );
    },

    renamePasskey: async (id, label) =>
      check<PasskeyView>(isPasskey)(
        await http.call('PATCH', idPath('/api/account/passkeys', id), { json: { label } }),
      ),

    async removePasskey(id) {
      await http.call('DELETE', idPath('/api/account/passkeys', id));
    },

    async sessions() {
      const v = await http.call('GET', '/api/account/sessions');
      return check<SessionView[]>((x) => Array.isArray(x) && x.every(isSession))(v);
    },

    async endSession(id) {
      await http.call('DELETE', idPath('/api/account/sessions', id));
    },

    async signOutOthers() {
      await http.call('POST', '/api/account/sessions/sign-out-others');
    },

    async newRecoveryCodes() {
      const v = await http.call('POST', '/api/account/recovery-codes');
      if (!isObject(v) || !Array.isArray(v['codes']) || !v['codes'].every(isStr)) {
        throw badResponse();
      }
      return v['codes'] as string[];
    },

    exportAll: async () =>
      check<AccountExport>(
        (v) => isObject(v) && isAccountView(v['account']) && Array.isArray(v['outcomes']),
      )(await http.call('GET', '/api/account/export')),

    async deleteAccount(confirmUsername) {
      await http.call('POST', '/api/account/delete', { json: { confirmUsername } });
    },

    events: async (before) =>
      check<AccountEventsPage>(isEventPage)(
        await http.call(
          'GET',
          before === null
            ? '/api/account/events'
            : `/api/account/events?before=${Math.trunc(before)}`,
        ),
      ),

    profiles: async () => checkProfilesView(await http.call('GET', '/api/profiles')),

    saveProfiles: async (profiles) =>
      checkProfilesView(await http.call('PUT', '/api/profiles', { json: { profiles } })),

    setActiveProfile: async (id) =>
      checkProfilesView(await http.call('PUT', '/api/profiles/active', { json: { active: id } })),

    favourites: async () => checkFavouritesView(await http.call('GET', '/api/favourites')),

    saveFavourites: async (favourites) =>
      checkFavouritesView(await http.call('PUT', '/api/favourites', { json: { favourites } })),

    settings: async () => checkAccountSettings(await http.call('GET', '/api/account/settings')),

    saveSettings: async (settings) =>
      checkAccountSettings(await http.call('PUT', '/api/account/settings', { json: settings })),
  };
}

export function createRemoteAdmin(http: Http): AdminApi {
  const account = check<AdminAccount>(isAdminAccount);
  const created = check<LinkCreated>(isLinkCreated);
  const settings = check<SignUpView>(isSignUpView);
  return {
    async accounts() {
      const v = await http.call('GET', '/api/admin/accounts');
      if (!isObject(v) || !Array.isArray(v['accounts']) || !v['accounts'].every(isAdminAccount)) {
        throw badResponse();
      }
      return v['accounts'] as AdminAccount[];
    },
    setDisabled: async (id, disabled) =>
      account(
        await http.call('PUT', idPath('/api/admin/accounts', id, '/disabled'), {
          json: { disabled },
        }),
      ),
    setRole: async (id, role) =>
      account(
        await http.call('PUT', idPath('/api/admin/accounts', id, '/role'), { json: { role } }),
      ),
    async deleteAccount(id) {
      await http.call('DELETE', idPath('/api/admin/accounts', id));
    },
    recoveryLink: async (id) =>
      created(await http.call('POST', idPath('/api/admin/accounts', id, '/recovery-link'))),
    invite: async (validHours) =>
      created(await http.call('POST', '/api/admin/invites', { json: { validHours } })),
    async links() {
      const v = await http.call('GET', '/api/admin/links');
      if (!isObject(v) || !Array.isArray(v['links']) || !v['links'].every(isLink)) {
        throw badResponse();
      }
      return v['links'] as LinkView[];
    },
    async revokeLink(id) {
      await http.call('DELETE', idPath('/api/admin/links', id));
    },
    signUpSettings: async () => settings(await http.call('GET', '/api/admin/sign-up')),
    setSignUpSettings: async (value) =>
      settings(await http.call('PUT', '/api/admin/sign-up', { json: value })),
    bulk: async (action) =>
      check<BulkResult>((v) => isObject(v) && isNum(v['accounts']))(
        await http.call('POST', '/api/admin/accounts/bulk', { json: action }),
      ),
    audit: async (before) =>
      check<AuditPage>(isAuditPage)(
        await http.call(
          'GET',
          before === null ? '/api/admin/audit' : `/api/admin/audit?before=${Math.trunc(before)}`,
        ),
      ),
  };
}
