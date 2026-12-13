/**
 * The screens before the app: sign in with a passkey, create an account, recover an account,
 * claim the first admin account, and the privacy notice. Also the screen of a recovery session
 * (add a new passkey) and the note for an invite or recovery link opened while signed in.
 *
 * - Sign-in needs no username: the browser offers the passkeys it holds for this site.
 * - Sign-up asks for a username, an optional passkey name and the privacy notice; the server
 *   answers with 8 recovery codes, which the app shows once.
 * - Recovery takes a username and a recovery code, or the token of an admin's recovery link
 *   from the address (`#/recover/<token>`), and gives a recovery session in which the only
 *   thing to do is add a new passkey.
 * - The claim is offered while the server says it is claimable (no admin yet, and a device
 *   token configured). It uses the device token the single-user app left on this phone, or one
 *   typed in, and sends the profiles edited on this phone. After it succeeds, the token and
 *   those profiles are deleted from the phone.
 *
 * Link tokens are dropped from the address as soon as the screen has read them. Usernames,
 * codes and tokens go to the server in POST bodies only and are never stored on the phone.
 */
import type { AuthState, MobilityProfile, ProfileId } from '@sprinter/contracts';
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import type { Auth } from '../auth.tsx';
import type { AccountApi } from '../engine/api.ts';
import { ApiFailure, failureText } from '../engine/http.ts';
import { UNSUPPORTED_TEXT } from '../engine/passkey.ts';
import {
  DEFAULT_PROFILES,
  isProfileId,
  PROFILE_ORDER,
  sanitizeProfiles,
} from '../domain/profiles.ts';
import { forgetLinkToken, href, navigate, type Route } from '../routes.ts';
import { useApp } from '../state.tsx';
import type { Store } from '../storage/db.ts';
import { PrivacyNotice } from './PrivacyScreen.tsx';

const USERNAME = /^[A-Za-z0-9_-]{3,24}$/;
const LABEL = /^[^\p{Cc}]{1,60}$/u;
const DEVICE_TOKEN = /^[A-Za-z0-9._~+/=-]{16,256}$/;
const CODE = /^[A-Za-z0-9 -]{1,64}$/;

export interface SignedOutProps {
  readonly route: Route;
  readonly auth: Auth;
  readonly state: AuthState;
  readonly account: AccountApi;
  readonly store: Store;
  readonly passkeysSupported: boolean;
}

/** Problems with a username and passkey name, in plain words; empty when fine. */
function accountProblems(username: string, label: string): string[] {
  const problems: string[] = [];
  if (!USERNAME.test(username)) {
    problems.push('A username has 3–24 letters, digits, - or _.');
  }
  if (label !== '' && !LABEL.test(label)) {
    problems.push('A passkey name has at most 60 characters.');
  }
  return problems;
}

function Shell(props: { readonly children: ReactNode }) {
  return (
    <div className="shell">
      <header className="app-header">
        <h1>Sprinter</h1>
      </header>
      <main id="main" className="main">
        {props.children}
        <p className="sub">
          <a href={href({ name: 'privacy' })}>Privacy notice</a>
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

function UsernameField(props: { readonly value: string; readonly onChange: (v: string) => void }) {
  return (
    <HelpedField
      label="Username"
      help={
        '3–24 letters, digits, - or _. No e-mail address or real name: the admin of this ' +
        'server can see your username, other people cannot.'
      }
      input={({ id, describedBy }) => (
        <input
          id={id}
          aria-describedby={describedBy}
          name="username"
          autoComplete="username"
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
      <span>Passkey name (optional)</span>
      <input
        name="passkey-name"
        autoComplete="off"
        maxLength={60}
        value={props.value}
        placeholder="For example: iPhone"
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
        <summary>Read the privacy notice</summary>
        <PrivacyNotice retention={props.state} />
      </details>
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={props.checked}
          onChange={(e) => props.onChange(e.target.checked)}
        />
        <span>I have read the privacy notice and accept it</span>
      </label>
    </>
  );
}

function NoPasskeys(props: { readonly supported: boolean }) {
  return props.supported ? null : (
    <p className="error" role="alert">
      {UNSUPPORTED_TEXT}
    </p>
  );
}

export function SignedOutScreens(props: SignedOutProps) {
  const r = props.route;
  if (r.name === 'privacy') {
    return (
      <Shell>
        <section className="screen privacy-screen" aria-labelledby="privacy-title">
          <h2 id="privacy-title">Privacy notice</h2>
          <PrivacyNotice retention={props.state} />
          <a className="button subtle" href={href({ name: 'search' })}>
            Back
          </a>
        </section>
      </Shell>
    );
  }
  if (r.name === 'signup' && !props.state.claimable) {
    return (
      <Shell>
        <SignUp {...props} invite={r.invite} />
      </Shell>
    );
  }
  if (r.name === 'recover' && !props.state.claimable) {
    return (
      <Shell>
        <Recover {...props} token={r.token} />
      </Shell>
    );
  }
  return <Shell>{props.state.claimable ? <Claim {...props} /> : <SignIn {...props} />}</Shell>;
}

// ---- sign in --------------------------------------------------------------------------------

function SignIn(props: SignedOutProps) {
  const { auth, state, account } = props;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const signIn = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      auth.accept(await account.signIn());
    } catch (e) {
      setError(failureText(e));
      setBusy(false);
    }
  };
  const noAdmin = state.signUp === 'unavailable';
  return (
    <section className="screen sign-in" aria-labelledby="sign-in-title">
      <h2 id="sign-in-title">Sign in</h2>
      {auth.notice !== null && (
        <p className="note" role="status">
          {auth.notice}
        </p>
      )}
      {noAdmin ? (
        <p>
          This Sprinter server has no admin account yet, and no device token is set up to create one
          (SPRINTER_DEVICE_TOKEN_SHA256 on the server). Nobody can sign up until then.
        </p>
      ) : (
        <>
          <p>
            Sprinter plans tight train and metro connections, shown as bets. Sign in with the
            passkey you made when you created your account (Face ID, fingerprint or your screen
            lock).
          </p>
          <NoPasskeys supported={props.passkeysSupported} />
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void signIn()}
          >
            {busy ? 'Waiting for your passkey…' : 'Sign in with a passkey'}
          </button>
          {error !== null && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <ul className="link-list">
            {(state.signUp === 'open' || state.signUp === 'invite') && (
              <li>
                <a href={href({ name: 'signup', invite: null })}>
                  {state.signUp === 'open'
                    ? 'Create an account'
                    : 'Create an account (with an invite link)'}
                </a>
              </li>
            )}
            <li>
              <a href={href({ name: 'recover', token: null })}>
                Lost your passkey? Recover your account
              </a>
            </li>
          </ul>
        </>
      )}
    </section>
  );
}

// ---- sign up --------------------------------------------------------------------------------

function SignUp(props: SignedOutProps & { readonly invite: string | null }) {
  const { auth, state, account } = props;
  const [invite, setInvite] = useState<string | null>(props.invite);
  const [username, setUsername] = useState('');
  const [label, setLabel] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  // An invite token from the address: keep it here, drop it from the address.
  if (props.invite !== null && props.invite !== invite) {
    setInvite(props.invite);
  }
  useEffect(() => {
    if (props.invite !== null) {
      forgetLinkToken({ name: 'signup', invite: null });
    }
  }, [props.invite]);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const name = username.trim();
    const found = accountProblems(name, label.trim());
    if (!accepted) {
      found.push('Accept the privacy notice to create an account.');
    }
    setProblems(found);
    if (found.length > 0) {
      return;
    }
    setBusy(true);
    try {
      auth.acceptNew(await account.signUp({ username: name, label: label.trim() || null }, invite));
      navigate({ name: 'search' });
    } catch (err) {
      setProblems([failureText(err)]);
      setBusy(false);
    }
  };

  const back = (
    <a className="button subtle" href={href({ name: 'search' })}>
      Back to sign-in
    </a>
  );
  if (state.signUp === 'closed' || state.signUp === 'unavailable') {
    return (
      <section className="screen sign-up" aria-labelledby="sign-up-title">
        <h2 id="sign-up-title">Create an account</h2>
        <p>
          {state.signUp === 'closed'
            ? 'Sign-up is closed on this Sprinter server.'
            : 'Sign-up opens once this Sprinter server has its admin account.'}
        </p>
        {back}
      </section>
    );
  }
  if (state.signUp === 'invite' && invite === null) {
    return (
      <section className="screen sign-up" aria-labelledby="sign-up-title">
        <h2 id="sign-up-title">Create an account</h2>
        <p>
          Sign-up on this Sprinter server needs an invite link from its admin. Open the link you
          were sent.
        </p>
        {back}
      </section>
    );
  }
  return (
    <section className="screen sign-up" aria-labelledby="sign-up-title">
      <h2 id="sign-up-title">Create an account</h2>
      {invite !== null && <p className="note">You were invited: this link works once.</p>}
      <p className="sub">
        Your account gets a passkey on this device instead of a password, and 8 recovery codes in
        case you lose it.
      </p>
      <NoPasskeys supported={props.passkeysSupported} />
      <form onSubmit={(e) => void submit(e)} noValidate>
        <UsernameField value={username} onChange={setUsername} />
        <PasskeyNameField value={label} onChange={setLabel} />
        <PrivacyConsent state={state} checked={accepted} onChange={setAccepted} />
        <Problems items={problems} />
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? 'Waiting for your passkey…' : 'Create account with a passkey'}
        </button>
      </form>
      {back}
    </section>
  );
}

// ---- recovery -------------------------------------------------------------------------------

function Recover(props: SignedOutProps & { readonly token: string | null }) {
  const { auth, account } = props;
  const [token, setToken] = useState<string | null>(props.token);
  const [username, setUsername] = useState('');
  const [code, setCode] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  // A recovery link token from the address: keep it here, drop it from the address.
  if (props.token !== null && props.token !== token) {
    setToken(props.token);
  }
  useEffect(() => {
    if (props.token !== null) {
      forgetLinkToken({ name: 'recover', token: null });
    }
  }, [props.token]);

  const run = async (call: () => Promise<AuthState>, refused: string): Promise<void> => {
    setBusy(true);
    setProblems([]);
    try {
      auth.accept(await call());
    } catch (err) {
      const text =
        err instanceof ApiFailure && err.code === 'recovery-failed' ? refused : failureText(err);
      setProblems([text]);
      setBusy(false);
    }
  };

  const submitCode = (e: FormEvent): void => {
    e.preventDefault();
    const name = username.trim();
    const found: string[] = [];
    if (!USERNAME.test(name)) {
      found.push('A username has 3–24 letters, digits, - or _.');
    }
    if (!CODE.test(code.trim())) {
      found.push('Type one of your recovery codes.');
    }
    setProblems(found);
    if (found.length === 0) {
      void run(
        () => account.recover(name, code.trim()),
        'This username and recovery code do not match.',
      );
    }
  };

  return (
    <section className="screen recover" aria-labelledby="recover-title">
      <h2 id="recover-title">Recover your account</h2>
      <p className="sub">
        Recovery lets you add a new passkey, nothing else, within 15 minutes. Adding it signs out
        every other session of your account.
      </p>
      {token !== null ? (
        <>
          <p>You opened a recovery link from the admin of this server. It works once.</p>
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() =>
              void run(
                () => account.recoverWithLink(token),
                'This recovery link does not work: it was used, has expired or is unknown.',
              )
            }
          >
            Use this recovery link
          </button>
          <Problems items={problems} />
        </>
      ) : (
        <form onSubmit={submitCode} noValidate>
          <UsernameField value={username} onChange={setUsername} />
          <HelpedField
            label="Recovery code"
            help="Each code works once."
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
            Recover
          </button>
        </form>
      )}
      <p className="sub">No codes left? Ask the admin of this server for a recovery link.</p>
      <a className="button subtle" href={href({ name: 'search' })}>
        Back to sign-in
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
    const token = phone.token ?? typedToken.trim();
    const found = accountProblems(name, label.trim());
    if (!DEVICE_TOKEN.test(token)) {
      found.push('That does not look like a device token (16–256 letters, digits or -._~+/=).');
    }
    if (!accepted) {
      found.push('Accept the privacy notice to create the account.');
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
      } catch {
        // The server refuses the token from now on; a leftover copy opens nothing.
      }
      auth.acceptNew(result);
      navigate({ name: 'search' });
    } catch (err) {
      setProblems([failureText(err)]);
      setBusy(false);
    }
  };

  return (
    <section className="screen claim" aria-labelledby="claim-title">
      <h2 id="claim-title">Create your admin account</h2>
      <p>
        This Sprinter server has no admin account yet. The first account is created with the
        server&apos;s device token and becomes its admin: it decides who may sign up. It also gets
        the outcomes and the learning setting the server already holds.
      </p>
      <NoPasskeys supported={props.passkeysSupported} />
      {phone === null ? (
        <p role="status">Looking for a device token on this phone…</p>
      ) : (
        <form onSubmit={(e) => void submit(e)} noValidate>
          {phone.token !== null ? (
            <p className="note">
              This phone holds the device token of the earlier Sprinter app. It is used for this,
              then deleted from the phone.
            </p>
          ) : (
            <HelpedField
              label="Device token"
              help={
                'The token whose SHA-256 is SPRINTER_DEVICE_TOKEN_SHA256 on the server. It is ' +
                'not stored on this phone.'
              }
              input={({ id, describedBy }) => (
                <input
                  id={id}
                  aria-describedby={describedBy}
                  type="password"
                  name="device-token"
                  autoComplete="off"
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
              Your edited profiles on this phone ({phone.profiles.map((p) => p.label).join(', ')})
              go with the account.
            </p>
          )}
          <UsernameField value={username} onChange={setUsername} />
          <PasskeyNameField value={label} onChange={setLabel} />
          <PrivacyConsent state={state} checked={accepted} onChange={setAccepted} />
          <Problems items={problems} />
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? 'Waiting for your passkey…' : 'Create admin account with a passkey'}
          </button>
        </form>
      )}
    </section>
  );
}

// ---- a recovery session ---------------------------------------------------------------------

export function RecoveryPasskeyScreen(props: {
  readonly auth: Auth;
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
      setProblems(['A passkey name has at most 60 characters.']);
      return;
    }
    setBusy(true);
    setProblems([]);
    try {
      await account.addPasskey(name || null);
      // The server answered with a new full session.
      navigate({ name: 'search' });
      await auth.refresh();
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
    auth.signedOut('Recovery cancelled.');
  };

  return (
    <Shell>
      <section className="screen recovery-passkey" aria-labelledby="recovery-passkey-title">
        <h2 id="recovery-passkey-title">Add a new passkey</h2>
        <p>
          Recovery accepted. Add a new passkey on this device to get back into your account. This
          signs out every other session of your account. You have 15 minutes.
        </p>
        <NoPasskeys supported={props.passkeysSupported} />
        <form onSubmit={(e) => void add(e)} noValidate>
          <PasskeyNameField value={label} onChange={setLabel} />
          <Problems items={problems} />
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? 'Waiting for your passkey…' : 'Add passkey'}
          </button>
        </form>
        <button type="button" className="button subtle" onClick={() => void cancel()}>
          Cancel and sign out
        </button>
      </section>
    </Shell>
  );
}

// ---- a link opened while signed in ------------------------------------------------------------

export function LinkWhileSignedIn(props: { readonly route: Route }) {
  const app = useApp();
  const { route } = props;
  const hasToken =
    (route.name === 'signup' && route.invite !== null) ||
    (route.name === 'recover' && route.token !== null);
  useEffect(() => {
    if (hasToken) {
      forgetLinkToken(
        route.name === 'signup'
          ? { name: 'signup', invite: null }
          : { name: 'recover', token: null },
      );
    }
  }, [hasToken, route.name]);
  return (
    <section className="screen" aria-labelledby="link-title">
      <h2 id="link-title">You are signed in</h2>
      <p>
        {app.user === null
          ? 'Sign-up and recovery are for people who are not signed in.'
          : `You are signed in as ${app.user.username}. Sign-up and recovery links are for people who are not signed in.`}
      </p>
      <a className="button subtle" href={href({ name: 'search' })}>
        Go to search
      </a>
    </section>
  );
}
