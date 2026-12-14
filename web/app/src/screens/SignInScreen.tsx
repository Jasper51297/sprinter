/**
 * The screens before the app: sign in with a passkey, create an account, recover an account,
 * claim the first admin account, and the privacy notice. Also the screen of a recovery session
 * (add a new passkey) and the note for an invite or recovery link opened while signed in.
 *
 * - Sign-in needs no username: the browser offers the passkeys it holds for this site.
 * - Sign-up asks for a username, an optional passkey name and the privacy notice; the server
 *   answers with 8 recovery codes, which the app shows once.
 * - Recovery takes a username and a recovery code, or the token of an admin's recovery link
 *   (read from the address before anything else, `link.ts`), and gives a recovery session in
 *   which the only thing to do is add a new passkey. That screen names the account being
 *   recovered, with "Not yours? Cancel", because a recovery link can be sent by anyone who has
 *   one for their own account.
 * - The claim is offered while the server says it is claimable (no admin yet, and a device
 *   token configured). It uses the device token the single-user app left on this phone, or one
 *   typed in ("Use a different token"), and sends the profiles edited on this phone. After it
 *   succeeds, the token and those profiles are deleted from the phone, and the phone notes the
 *   new account as the one its earlier outcomes belong to (`legacyOwner`).
 *
 * Usernames, codes and tokens go to the server in POST bodies only and are never stored on the
 * phone; a link token is forgotten once used.
 */
import {
  ACCOUNT_LIMITS,
  type AuthState,
  type MobilityProfile,
  type ProfileId,
} from '@sprinter/contracts';
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import { noticeText, type Auth } from '../auth.tsx';
import type { AccountApi } from '../engine/api.ts';
import { ApiFailure, failureText } from '../engine/http.ts';
import { unsupportedText } from '../engine/passkey.ts';
import {
  DEFAULT_PROFILES,
  isProfileId,
  PROFILE_ORDER,
  sanitizeProfiles,
} from '../domain/profiles.ts';
import { t } from '../i18n/index.ts';
import { Trans } from '../i18n/react.tsx';
import type { LinkCapture, LinkToken } from '../link.ts';
import { href, navigate, type Route } from '../routes.ts';
import { useApp } from '../state.tsx';
import type { Store } from '../storage/db.ts';
import { PrivacyNotice } from './PrivacyScreen.tsx';

const USERNAME = new RegExp(ACCOUNT_LIMITS.usernamePattern);
const LABEL = /^[^\p{Cc}]{1,60}$/u;
const DEVICE_TOKEN = /^[A-Za-z0-9._~+/=-]{16,256}$/;
const CODE = /^[A-Za-z0-9 -]{1,64}$/;

export interface SignedOutProps {
  readonly route: Route;
  readonly auth: Auth;
  readonly state: AuthState;
  readonly account: AccountApi;
  readonly store: Store;
  /** The invite or recovery link read from the address; null when there is none. */
  readonly link: LinkToken | null;
  readonly links: LinkCapture;
  readonly passkeysSupported: boolean;
}

/** A username the server refuses whatever else (its reserved names and prefixes). */
export function reservedUsername(username: string): boolean {
  const name = username.toLowerCase();
  return (
    (ACCOUNT_LIMITS.reservedUsernames as readonly string[]).includes(name) ||
    ACCOUNT_LIMITS.reservedPrefixes.some((prefix) => name.startsWith(prefix))
  );
}

/** Problems with a username and passkey name, in plain words; empty when fine. */
function accountProblems(username: string, label: string): string[] {
  const problems: string[] = [];
  if (!USERNAME.test(username)) {
    problems.push(t('auth.usernameRule'));
  } else if (reservedUsername(username)) {
    problems.push(t('auth.usernameReserved'));
  }
  if (label !== '' && !LABEL.test(label)) {
    problems.push(t('auth.passkeyNameTooLong'));
  }
  return problems;
}

function Shell(props: { readonly children: ReactNode }) {
  return (
    <div className="shell">
      <header className="app-header">
        <h1>{t('app.name')}</h1>
      </header>
      <main id="main" className="main">
        {props.children}
        <p className="sub">
          <a href={href({ name: 'privacy' })}>{t('auth.privacyLink')}</a>
        </p>
      </main>
    </div>
  );
}

function Problems(props: { readonly items: readonly string[] }) {
  if (props.items.length === 0) {
    return null;
  }
  return (
    <ul className="error" role="alert">
      {props.items.map((p) => (
        <li key={p}>{p}</li>
      ))}
    </ul>
  );
}

/** A text field with a help line under it, linked for screen readers. */
function HelpedField(props: {
  readonly label: string;
  readonly help: string;
  readonly input: (ids: { id: string; describedBy: string }) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{props.label}</label>
      {props.input({ id, describedBy: `${id}-help` })}
      <span id={`${id}-help`} className="sub">
        {props.help}
      </span>
    </div>
  );
}

function UsernameField(props: {
  readonly value: string;
  readonly onChange: (v: string) => void;
  /** "off" where a password manager must not pair it with a secret field (the claim). */
  readonly autoComplete?: string;
}) {
  return (
    <HelpedField
      label={t('auth.username')}
      help={t('auth.usernameHelp')}
      input={({ id, describedBy }) => (
        <input
          id={id}
          aria-describedby={describedBy}
          name="username"
          autoComplete={props.autoComplete ?? 'username'}
          autoCapitalize="none"
          spellCheck={false}
          maxLength={24}
          value={props.value}
          onChange={(e) => props.onChange(e.target.value)}
        />
      )}
    />
  );
}

function PasskeyNameField(props: {
  readonly value: string;
  readonly onChange: (v: string) => void;
}) {
  return (
    <label className="field">
      <span>{t('auth.passkeyName')}</span>
      <input
        name="passkey-name"
        autoComplete="off"
        maxLength={60}
        value={props.value}
        placeholder={t('auth.passkeyNamePlaceholder')}
        onChange={(e) => props.onChange(e.target.value)}
      />
    </label>
  );
}

function PrivacyConsent(props: {
  readonly state: AuthState;
  readonly checked: boolean;
  readonly onChange: (v: boolean) => void;
}) {
  return (
    <>
      <details className="privacy-details">
        <summary>{t('auth.readPrivacy')}</summary>
        <PrivacyNotice retention={props.state} />
      </details>
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={props.checked}
          onChange={(e) => props.onChange(e.target.checked)}
        />
        <span>{t('auth.acceptPrivacy')}</span>
      </label>
    </>
  );
}

function NoPasskeys(props: { readonly supported: boolean }) {
  return props.supported ? null : (
    <p className="error" role="alert">
      {unsupportedText()}
    </p>
  );
}

export function SignedOutScreens(props: SignedOutProps) {
  const r = props.route;
  if (r.name === 'privacy') {
    return (
      <Shell>
        <section className="screen privacy-screen" aria-labelledby="privacy-title">
          <h2 id="privacy-title">{t('privacy.title')}</h2>
          <PrivacyNotice retention={props.state} />
          <a className="button subtle" href={href({ name: 'search' })}>
            {t('auth.back')}
          </a>
        </section>
      </Shell>
    );
  }
  if (r.name === 'signup' && !props.state.claimable) {
    return (
      <Shell>
        <SignUp {...props} />
      </Shell>
    );
  }
  if (r.name === 'recover' && !props.state.claimable) {
    return (
      <Shell>
        <Recover {...props} />
      </Shell>
    );
  }
  return <Shell>{props.state.claimable ? <Claim {...props} /> : <SignIn {...props} />}</Shell>;
}

// ---- sign in --------------------------------------------------------------------------------

function SignIn(props: SignedOutProps) {
  const { auth, state, account } = props;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const signIn = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      auth.accept(await account.signIn());
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  const noAdmin = state.signUp === 'unavailable';
  return (
    <section className="screen sign-in" aria-labelledby="sign-in-title">
      <h2 id="sign-in-title">{t('auth.signIn.title')}</h2>
      {auth.notice !== null && (
        <p className="note" role="status">
          {noticeText(auth.notice)}
        </p>
      )}
      {noAdmin ? (
        <p>{t('auth.signIn.noAdmin')}</p>
      ) : (
        <>
          <p>{t('auth.signIn.intro')}</p>
          <NoPasskeys supported={props.passkeysSupported} />
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void signIn()}
          >
            {busy ? t('auth.waitingForPasskey') : t('auth.signIn.button')}
          </button>
          {error !== null && (
            <p className="error" role="alert">
              {failureText(error)}
            </p>
          )}
          <ul className="link-list">
            {(state.signUp === 'open' || state.signUp === 'invite') && (
              <li>
                <a href={href({ name: 'signup' })}>
                  {state.signUp === 'open'
                    ? t('auth.signIn.createAccount')
                    : t('auth.signIn.createAccountInvite')}
                </a>
              </li>
            )}
            <li>
              <a href={href({ name: 'recover' })}>{t('auth.signIn.lostPasskey')}</a>
            </li>
          </ul>
        </>
      )}
    </section>
  );
}

// ---- sign up --------------------------------------------------------------------------------

function SignUp(props: SignedOutProps) {
  const { auth, state, account, links } = props;
  const link = props.link?.kind === 'invite' ? props.link : null;
  const invite = link?.token ?? null;
  const [username, setUsername] = useState('');
  const [label, setLabel] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const name = username.trim();
    const found = accountProblems(name, label.trim());
    if (!accepted) {
      found.push(t('auth.signUp.acceptPrivacy'));
    }
    setProblems(found);
    if (found.length > 0) {
      return;
    }
    setBusy(true);
    try {
      auth.acceptNew(await account.signUp({ username: name, label: label.trim() || null }, invite));
      links.clear();
      navigate({ name: 'search' });
    } catch (err) {
      setProblems([failureText(err)]);
      setBusy(false);
    }
  };

  const back = (
    <a className="button subtle" href={href({ name: 'search' })}>
      {t('auth.backToSignIn')}
    </a>
  );
  if (state.signUp === 'closed' || state.signUp === 'unavailable') {
    return (
      <section className="screen sign-up" aria-labelledby="sign-up-title">
        <h2 id="sign-up-title">{t('auth.signUp.title')}</h2>
        <p>{state.signUp === 'closed' ? t('auth.signUp.closed') : t('auth.signUp.unavailable')}</p>
        {back}
      </section>
    );
  }
  if (link !== null && invite === null) {
    return (
      <section className="screen sign-up" aria-labelledby="sign-up-title">
        <h2 id="sign-up-title">{t('auth.signUp.title')}</h2>
        <p role="alert">{t('auth.signUp.inviteIncomplete')}</p>
        {back}
      </section>
    );
  }
  if (state.signUp === 'invite' && invite === null) {
    return (
      <section className="screen sign-up" aria-labelledby="sign-up-title">
        <h2 id="sign-up-title">{t('auth.signUp.title')}</h2>
        <p>{t('auth.signUp.inviteNeeded')}</p>
        {back}
      </section>
    );
  }
  return (
    <section className="screen sign-up" aria-labelledby="sign-up-title">
      <h2 id="sign-up-title">{t('auth.signUp.title')}</h2>
      {invite !== null && <p className="note">{t('auth.signUp.invited')}</p>}
      <p className="sub">{t('auth.signUp.intro')}</p>
      <NoPasskeys supported={props.passkeysSupported} />
      <form onSubmit={(e) => void submit(e)} noValidate>
        <UsernameField value={username} onChange={setUsername} />
        <PasskeyNameField value={label} onChange={setLabel} />
        <PrivacyConsent state={state} checked={accepted} onChange={setAccepted} />
        <Problems items={problems} />
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? t('auth.waitingForPasskey') : t('auth.signUp.button')}
        </button>
      </form>
      {back}
    </section>
  );
}

// ---- recovery -------------------------------------------------------------------------------

function Recover(props: SignedOutProps) {
  const { auth, account, links } = props;
  const link = props.link?.kind === 'recovery' ? props.link : null;
  const token = link?.token ?? null;
  const [username, setUsername] = useState('');
  const [code, setCode] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const run = async (call: () => Promise<AuthState>, refused: () => string): Promise<void> => {
    setBusy(true);
    setProblems([]);
    try {
      const state = await call();
      links.clear();
      auth.accept(state);
    } catch (err) {
      const text =
        err instanceof ApiFailure && err.code === 'recovery-failed' ? refused() : failureText(err);
      setProblems([text]);
      setBusy(false);
    }
  };

  const submitCode = (e: FormEvent): void => {
    e.preventDefault();
    const name = username.trim();
    const found: string[] = [];
    if (!USERNAME.test(name)) {
      found.push(t('auth.usernameRule'));
    }
    if (!CODE.test(code.trim())) {
      found.push(t('auth.recover.typeCode'));
    }
    setProblems(found);
    if (found.length === 0) {
      void run(
        () => account.recover(name, code.trim()),
        () => t('auth.recover.codeMismatch'),
      );
    }
  };

  return (
    <section className="screen recover" aria-labelledby="recover-title">
      <h2 id="recover-title">{t('auth.recover.title')}</h2>
      <p className="sub">{t('auth.recover.intro')}</p>
      {link !== null && token === null && <p role="alert">{t('auth.recover.linkIncomplete')}</p>}
      {token !== null ? (
        <>
          <p>{t('auth.recover.linkOpened')}</p>
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() =>
              void run(
                () => account.recoverWithLink(token),
                () => t('auth.recover.linkRefused'),
              )
            }
          >
            {t('auth.recover.useLink')}
          </button>
          <Problems items={problems} />
        </>
      ) : (
        <form onSubmit={submitCode} noValidate>
          <UsernameField value={username} onChange={setUsername} />
          <HelpedField
            label={t('auth.recover.code')}
            help={t('auth.recover.codeHelp')}
            input={({ id, describedBy }) => (
              <input
                id={id}
                aria-describedby={describedBy}
                name="recovery-code"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                maxLength={64}
                value={code}
                onChange={(e) => setCode(e.target.value)}
              />
            )}
          />
          <Problems items={problems} />
          <button type="submit" className="button primary" disabled={busy}>
            {t('auth.recover.button')}
          </button>
        </form>
      )}
      <p className="sub">{t('auth.recover.noCodes')}</p>
      <a className="button subtle" href={href({ name: 'search' })}>
        {t('auth.backToSignIn')}
      </a>
    </section>
  );
}

// ---- the claim ------------------------------------------------------------------------------

/** Two JSON values with the same content (key order aside). */
function sameJson(a: unknown, b: unknown): boolean {
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) {
    return a === b;
  }
  if (Array.isArray(a) !== Array.isArray(b)) {
    return false;
  }
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  return (
    ka.length === kb.length &&
    ka.every((k) => sameJson((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k]))
  );
}

interface PhoneLeftovers {
  readonly token: string | null;
  readonly profiles: MobilityProfile[];
  readonly activeProfile: ProfileId | null;
}

/** What the single-user app left on this phone: its device token and edited profiles. */
async function leftovers(store: Store): Promise<PhoneLeftovers> {
  const [token, profiles, active] = await Promise.all([
    store.get('deviceToken'),
    store.get('profiles'),
    store.get('activeProfile'),
  ]);
  const set = sanitizeProfiles(profiles);
  return {
    token: typeof token === 'string' && token !== '' ? token : null,
    profiles: PROFILE_ORDER.map((id) => set[id]).filter(
      (p) => !sameJson(p, DEFAULT_PROFILES[p.id]),
    ),
    activeProfile: isProfileId(active) ? active : null,
  };
}

async function forgetLeftovers(store: Store): Promise<void> {
  await Promise.all([
    store.remove('deviceToken'),
    store.remove('profiles'),
    store.remove('activeProfile'),
  ]);
}

function Claim(props: SignedOutProps) {
  const { auth, state, account, store } = props;
  const [phone, setPhone] = useState<PhoneLeftovers | null>(null);
  const [typedToken, setTypedToken] = useState('');
  /** Type a token even though the phone holds one. */
  const [typeOwn, setTypeOwn] = useState(false);
  const [username, setUsername] = useState('');
  const [label, setLabel] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    leftovers(store).then(
      (found) => {
        if (!cancelled) {
          setPhone(found);
        }
      },
      () => {
        if (!cancelled) {
          setPhone({ token: null, profiles: [], activeProfile: null });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [store]);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (phone === null) {
      return;
    }
    const name = username.trim();
    const token = phone.token !== null && !typeOwn ? phone.token : typedToken.trim();
    const found = accountProblems(name, label.trim());
    if (!DEVICE_TOKEN.test(token)) {
      found.push(t('auth.claim.tokenInvalid'));
    }
    if (!accepted) {
      found.push(t('auth.claim.acceptPrivacy'));
    }
    setProblems(found);
    if (found.length > 0) {
      return;
    }
    setBusy(true);
    try {
      const result = await account.claim(
        token,
        { username: name, label: label.trim() || null },
        { profiles: phone.profiles, activeProfile: phone.activeProfile },
      );
      try {
        await forgetLeftovers(store);
        // Outcomes an earlier version logged on this phone belong to this account.
        if (result.state.account !== null) {
          await store.set('legacyOwner', result.state.account.id);
        }
      } catch {
        // The server refuses the token from now on; a leftover copy opens nothing.
      }
      auth.acceptNew(result);
      navigate({ name: 'search' });
    } catch (err) {
      if (err instanceof ApiFailure && err.code === 'claim-unavailable') {
        // Someone else claimed it meanwhile: back to the sign-in screen, with the reason.
        void auth.refresh(() => failureText(err));
        return;
      }
      setProblems([failureText(err)]);
      setBusy(false);
    }
  };

  return (
    <section className="screen claim" aria-labelledby="claim-title">
      <h2 id="claim-title">{t('auth.claim.title')}</h2>
      <p>{t('auth.claim.intro')}</p>
      <NoPasskeys supported={props.passkeysSupported} />
      {phone === null ? (
        <p role="status">{t('auth.claim.looking')}</p>
      ) : (
        <form onSubmit={(e) => void submit(e)} noValidate>
          {phone.token !== null && !typeOwn ? (
            <div className="note">
              <p>{t('auth.claim.phoneToken')}</p>
              <button type="button" className="button subtle" onClick={() => setTypeOwn(true)}>
                {t('auth.claim.otherToken')}
              </button>
            </div>
          ) : (
            <HelpedField
              label={t('auth.claim.token')}
              help={t('auth.claim.tokenHelp')}
              input={({ id, describedBy }) => (
                <input
                  id={id}
                  aria-describedby={describedBy}
                  type="password"
                  name="device-token"
                  autoComplete="one-time-code"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={typedToken}
                  onChange={(e) => setTypedToken(e.target.value)}
                />
              )}
            />
          )}
          {phone.profiles.length > 0 && (
            <p className="sub">
              {t('auth.claim.profiles', {
                profiles: phone.profiles.map((p) => p.label).join(', '),
              })}
            </p>
          )}
          <UsernameField value={username} onChange={setUsername} autoComplete="off" />
          <PasskeyNameField value={label} onChange={setLabel} />
          <PrivacyConsent state={state} checked={accepted} onChange={setAccepted} />
          <Problems items={problems} />
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t('auth.waitingForPasskey') : t('auth.claim.button')}
          </button>
        </form>
      )}
    </section>
  );
}

// ---- a recovery session ---------------------------------------------------------------------

export function RecoveryPasskeyScreen(props: {
  readonly auth: Auth;
  /** The account the recovery session belongs to. */
  readonly username: string;
  readonly account: AccountApi;
  readonly passkeysSupported: boolean;
}) {
  const { auth, account } = props;
  const [label, setLabel] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const add = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const name = label.trim();
    if (name !== '' && !LABEL.test(name)) {
      setProblems([t('auth.passkeyNameTooLong')]);
      return;
    }
    setBusy(true);
    setProblems([]);
    try {
      await account.addPasskey(name || null);
      // The server answered with a new full session; other tabs hear of it.
      navigate({ name: 'search' });
      await auth.changed();
    } catch (err) {
      setProblems([failureText(err)]);
      setBusy(false);
    }
  };

  const cancel = async (): Promise<void> => {
    try {
      await account.signOut();
    } catch {
      // A recovery session ends by itself after 15 minutes.
    }
    navigate({ name: 'search' });
    auth.signedOut(() => t('auth.recovery.cancelled'));
  };

  return (
    <Shell>
      <section className="screen recovery-passkey" aria-labelledby="recovery-passkey-title">
        <h2 id="recovery-passkey-title">{t('auth.recovery.title')}</h2>
        <div className="note recovering" role="status">
          <p>
            <Trans
              k="auth.recovery.recovering"
              params={{ username: <strong>{props.username}</strong> }}
            />
          </p>
          <p>{t('auth.recovery.notYours')}</p>
          <button type="button" className="button subtle" onClick={() => void cancel()}>
            {t('auth.recovery.notMine')}
          </button>
        </div>
        <p>{t('auth.recovery.intro')}</p>
        <NoPasskeys supported={props.passkeysSupported} />
        <form onSubmit={(e) => void add(e)} noValidate>
          <PasskeyNameField value={label} onChange={setLabel} />
          <Problems items={problems} />
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t('auth.waitingForPasskey') : t('auth.recovery.add')}
          </button>
        </form>
        <button type="button" className="button subtle" onClick={() => void cancel()}>
          {t('auth.recovery.cancelSignOut')}
        </button>
      </section>
    </Shell>
  );
}

// ---- a link opened while signed in ------------------------------------------------------------

/** A sign-up or recovery route while signed in (its link token, if any, is already dropped). */
export function LinkWhileSignedIn() {
  const app = useApp();
  return (
    <section className="screen" aria-labelledby="link-title">
      <h2 id="link-title">{t('auth.link.title')}</h2>
      <p>
        {app.user === null
          ? t('auth.link.anonymous')
          : t('auth.link.signedIn', { username: app.user.username })}
      </p>
      <a className="button subtle" href={href({ name: 'search' })}>
        {t('auth.link.toSearch')}
      </a>
    </section>
  );
}
