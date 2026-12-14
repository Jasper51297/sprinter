/**
 * The account screen (`#/account`): your passkeys (add, rename, remove), where you are signed in
 * (end one session or all others), new recovery codes, recent security events, export of
 * everything the server holds about you, sign-out, and deleting the account.
 *
 * Adding or removing a passkey, new recovery codes and deleting the account need a fresh
 * passkey check; the step-up dialog asks for it when the server does (`engine/session.ts`).
 * After that check, adding a passkey needs one more tap (the browser makes a passkey only right
 * after a tap). New recovery codes are shown once, here, and never stored. Passkey names are
 * shown without invisible formatting characters (Unicode Cf, such as right-to-left marks), so
 * a name cannot disguise itself.
 */
import {
  ACCOUNT_LIMITS,
  type AccountEvent,
  type PasskeyView,
  type SessionView,
} from '@sprinter/contracts';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { RecoveryCodes } from '../components/RecoveryCodes.tsx';
import { downloadJson } from '../download.ts';
import { ApiFailure, failureText } from '../engine/http.ts';
import { amsterdamDate, formatDateTime, formatDay } from '../domain/time.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

const LABEL = /^[^\p{Cc}]{1,60}$/u;

/** A passkey name as shown: without invisible formatting characters. */
export function shownLabel(label: string): string {
  return label.replace(/\p{Cf}/gu, '') || 'Passkey';
}

function Passkeys() {
  const app = useApp();
  const account = app.account;
  const [list, setList] = useState<PasskeyView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [newLabel, setNewLabel] = useState('');
  const [renaming, setRenaming] = useState<string | null>(null);
  const [renameText, setRenameText] = useState('');
  const [removing, setRemoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (): Promise<void> =>
      account.passkeys().then(
        (found) => {
          setList(found);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [account],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (work: () => Promise<string>): Promise<void> => {
    setBusy(true);
    setMessage(null);
    try {
      setMessage(await work());
      await load();
    } catch (e) {
      setMessage(
        e instanceof ApiFailure && e.kind === 'tap-again'
          ? e.message
          : `Not done: ${failureText(e)}`,
      );
    } finally {
      setBusy(false);
    }
  };

  const add = (e: FormEvent): void => {
    e.preventDefault();
    const label = newLabel.trim();
    if (label !== '' && !LABEL.test(label)) {
      setMessage('A passkey name has at most 60 characters.');
      return;
    }
    void act(async () => {
      const added = await account.addPasskey(label || null);
      setNewLabel('');
      return `Passkey "${shownLabel(added.label)}" added.`;
    });
  };

  const rename = (e: FormEvent, id: string): void => {
    e.preventDefault();
    const label = renameText.trim();
    if (!LABEL.test(label)) {
      setMessage('A passkey name has 1–60 characters.');
      return;
    }
    void act(async () => {
      await account.renamePasskey(id, label);
      setRenaming(null);
      return `Renamed to "${label}".`;
    });
  };

  if (error !== null) {
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  }
  if (list === null) {
    return <p role="status">Loading…</p>;
  }
  return (
    <>
      <ul className="item-list" aria-label="Your passkeys">
        {list.map((p) => (
          <li key={p.id} className="item">
            <strong>{shownLabel(p.label)}</strong>
            <span className="sub">
              Added {formatDay(p.createdAt)} · last used{' '}
              {p.lastUsedAt === null ? 'never' : formatDateTime(p.lastUsedAt)} ·{' '}
              {p.synced ? 'synced to your other devices' : 'on one device only'}
            </span>
            {renaming === p.id ? (
              <form className="inline-form" onSubmit={(e) => rename(e, p.id)} noValidate>
                <label className="field">
                  <span>New name for {shownLabel(p.label)}</span>
                  <input
                    maxLength={60}
                    value={renameText}
                    onChange={(e) => setRenameText(e.target.value)}
                  />
                </label>
                <div className="actions">
                  <button type="submit" className="button primary" disabled={busy}>
                    Save name
                  </button>
                  <button type="button" className="button subtle" onClick={() => setRenaming(null)}>
                    Cancel
                  </button>
                </div>
              </form>
            ) : removing === p.id ? (
              <div className="actions" role="group" aria-label={`Remove ${shownLabel(p.label)}?`}>
                <button
                  type="button"
                  className="button primary"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await account.removePasskey(p.id);
                      setRemoving(null);
                      return `Passkey "${shownLabel(p.label)}" removed.`;
                    })
                  }
                >
                  Remove {shownLabel(p.label)}
                </button>
                <button type="button" className="button subtle" onClick={() => setRemoving(null)}>
                  Keep it
                </button>
              </div>
            ) : (
              <div className="actions">
                <button
                  type="button"
                  className="button subtle"
                  aria-label={`Rename ${shownLabel(p.label)}`}
                  onClick={() => {
                    setRenaming(p.id);
                    setRenameText(shownLabel(p.label));
                  }}
                >
                  Rename
                </button>
                {list.length > 1 && (
                  <button
                    type="button"
                    className="button subtle"
                    aria-label={`Remove ${shownLabel(p.label)}`}
                    onClick={() => setRemoving(p.id)}
                  >
                    Remove
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {list.length === 1 && (
        <p className="sub">This is your only passkey: add another before you can remove it.</p>
      )}
      {list.length >= ACCOUNT_LIMITS.maxPasskeys ? (
        <p className="sub">
          An account holds at most {ACCOUNT_LIMITS.maxPasskeys} passkeys: remove one to add another.
        </p>
      ) : (
        <form className="inline-form" onSubmit={add} noValidate>
          <label className="field">
            <span>Name of the new passkey (optional)</span>
            <input
              maxLength={60}
              value={newLabel}
              placeholder="For example: laptop"
              onChange={(e) => setNewLabel(e.target.value)}
            />
          </label>
          <button type="submit" className="button subtle" disabled={busy}>
            Add a passkey
          </button>
        </form>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

function Sessions() {
  const app = useApp();
  const account = app.account;
  const [list, setList] = useState<SessionView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (): Promise<void> =>
      account.sessions().then(
        (found) => {
          setList(found);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [account],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (work: () => Promise<string>): Promise<void> => {
    setBusy(true);
    try {
      setMessage(await work());
      await load();
    } catch (e) {
      setMessage(`Not done: ${failureText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  if (error !== null) {
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  }
  if (list === null) {
    return <p role="status">Loading…</p>;
  }
  const others = list.filter((s) => !s.current);
  return (
    <>
      <ul className="item-list" aria-label="Where you are signed in">
        {list.map((s) => (
          <li key={s.id} className="item">
            <strong>{s.current ? 'This browser' : 'Another browser or device'}</strong>
            <span className="sub">
              Signed in {formatDateTime(s.createdAt)} · last used {formatDateTime(s.lastUsedAt)} ·
              ends by {formatDay(s.expiresAt)}
              {s.recoveryOnly ? ' · recovery only' : ''}
            </span>
            {!s.current && (
              <div className="actions">
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await account.endSession(s.id);
                      return 'That session is signed out.';
                    })
                  }
                >
                  Sign out there
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {others.length > 0 && (
        <button
          type="button"
          className="button subtle"
          disabled={busy}
          onClick={() =>
            void act(async () => {
              await account.signOutOthers();
              return 'Every other session is signed out.';
            })
          }
        >
          Sign out everywhere else
        </button>
      )}
      <p className="sub">
        An account has at most {ACCOUNT_LIMITS.maxSessions} sessions: signing in once more ends the
        oldest.
      </p>
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

function NewCodes() {
  const app = useApp();
  const [codes, setCodes] = useState<string[] | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const make = async (): Promise<void> => {
    setBusy(true);
    setMessage(null);
    try {
      setCodes(await app.account.newRecoveryCodes());
      setConfirming(false);
    } catch (e) {
      setMessage(`Not done: ${failureText(e)}`);
    } finally {
      setBusy(false);
    }
  };
  if (codes !== null) {
    return <RecoveryCodes codes={codes} onSaved={() => setCodes(null)} />;
  }
  return (
    <>
      <p className="sub">
        A recovery code and your username let you add a passkey when you have lost yours. New codes
        replace all earlier ones.
      </p>
      {confirming ? (
        <div className="actions" role="group" aria-label="Make new recovery codes?">
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void make()}
          >
            Make new codes (the old ones stop working)
          </button>
          <button type="button" className="button subtle" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </div>
      ) : (
        <button type="button" className="button subtle" onClick={() => setConfirming(true)}>
          New recovery codes
        </button>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

const EVENT_TEXT: Readonly<Partial<Record<AccountEvent['action'], string>>> = {
  'account.created': 'Account created',
  'account.claimed': 'Admin account claimed',
  'account.disabled': 'Account disabled',
  'account.enabled': 'Account enabled',
  'role.granted': 'Made an admin',
  'role.revoked': 'No longer an admin',
  'passkey.added': 'Passkey added',
  'passkey.renamed': 'Passkey renamed',
  'passkey.removed': 'Passkey removed',
  'recovery.code-used': 'Recovery code used',
  'recovery.link-used': 'Recovery link (created by an admin) used to add a passkey',
  'recovery.codes-replaced': 'New recovery codes made',
  'link.recovery-created': 'Recovery link created for this account',
  'link.revoked': 'Recovery link revoked',
  'session.ended': 'Session signed out',
  'sessions.ended': 'Sessions signed out',
};

const ACTOR_TEXT: Readonly<Record<AccountEvent['actor'], string>> = {
  you: 'by you',
  admin: 'by an admin',
  system: 'by the server',
};

/** Actions whose wording already says who acted: the server names the admin who created a
 * recovery link as the actor of its use. */
const SAYS_WHO: ReadonlySet<AccountEvent['action']> = new Set(['recovery.link-used']);

function eventText(e: AccountEvent): string {
  const text = EVENT_TEXT[e.action] ?? e.action;
  return SAYS_WHO.has(e.action) ? text : `${text} ${ACTOR_TEXT[e.actor]}`;
}

/** What happened to the account's security, newest first, and who did it. */
function SecurityEvents() {
  const app = useApp();
  const account = app.account;
  const [events, setEvents] = useState<AccountEvent[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (before: number | null): Promise<void> =>
      account.events(before).then(
        (page) => {
          setEvents((old) =>
            before === null || old === null ? [...page.entries] : [...old, ...page.entries],
          );
          setNext(page.nextBefore);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [account],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  const older = (before: number): void => {
    setBusy(true);
    void load(before).finally(() => setBusy(false));
  };

  return (
    <>
      <p className="sub">
        Check these after a recovery: an admin can create a recovery link for any account, and each
        use of one is listed here.
      </p>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {events === null ? (
        error === null && <p role="status">Loading…</p>
      ) : events.length === 0 ? (
        <p className="sub">No security events yet.</p>
      ) : (
        <ul className="item-list" aria-label="Security events">
          {events.map((e) => (
            <li key={e.id} className="item">
              <span>{eventText(e)}</span>
              <span className="sub">{formatDateTime(e.at)}</span>
            </li>
          ))}
        </ul>
      )}
      {next !== null && (
        <button type="button" className="button subtle" disabled={busy} onClick={() => older(next)}>
          Older events
        </button>
      )}
    </>
  );
}

function YourData() {
  const app = useApp();
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const exportAll = async (): Promise<void> => {
    setBusy(true);
    try {
      const data = await app.account.exportAll();
      downloadJson(data, `sprinter-account-${amsterdamDate(app.now())}.json`);
      setMessage(
        `Exported: your account, profiles, settings and ${data.outcomes.length} outcome(s).`,
      );
    } catch (e) {
      setMessage(`Not exported: ${failureText(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <p className="sub">
        One JSON file with everything the server holds about you: account, passkeys (without keys),
        sessions, profiles, learning setting, outcomes and the audit entries about your account. See
        the <a href={href({ name: 'privacy' })}>privacy notice</a>.
      </p>
      <button
        type="button"
        className="button subtle"
        disabled={busy}
        onClick={() => void exportAll()}
      >
        Export all my data
      </button>
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

function DeleteAccount(props: { readonly username: string }) {
  const app = useApp();
  const [typed, setTyped] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const remove = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (typed.trim().toLowerCase() !== props.username) {
      setMessage('Type your username exactly as it is to confirm.');
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await app.account.deleteAccount(typed.trim());
      await app.accountDeleted();
    } catch (err) {
      setMessage(`Not deleted: ${failureText(err)}`);
      setBusy(false);
    }
  };
  return (
    <form onSubmit={(e) => void remove(e)} noValidate>
      <p className="sub">
        Deletes your account and all its data from the server at once: passkeys, sessions, profiles,
        settings and every outcome. This cannot be undone. Export first if you want a copy.
      </p>
      <label className="field">
        <span>Type your username ({props.username}) to confirm</span>
        <input
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
        />
      </label>
      <button type="submit" className="button danger" disabled={busy}>
        Delete my account
      </button>
      {message !== null && (
        <p className="error" role="alert">
          {message}
        </p>
      )}
    </form>
  );
}

export function AccountScreen() {
  const app = useApp();
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const user = app.user;
  if (user === null) {
    return (
      <section className="screen" aria-labelledby="account-title">
        <h2 id="account-title">Account</h2>
        <p role="alert">{app.server.error ?? 'Your Sprinter server cannot be reached.'}</p>
      </section>
    );
  }
  return (
    <section className="screen account-screen" aria-labelledby="account-title">
      <h2 id="account-title">Account</h2>
      <p>
        Signed in as <strong>{user.username}</strong>
        {user.role === 'admin' ? ' (admin)' : ''}. Account created on {formatDay(user.createdAt)}.
      </p>
      <button
        type="button"
        className="button subtle"
        onClick={() => {
          setSignOutError(null);
          app.signOut().catch((e: unknown) => setSignOutError(`Not signed out: ${failureText(e)}`));
        }}
      >
        Sign out
      </button>
      {signOutError !== null && (
        <p className="error" role="alert">
          {signOutError}
        </p>
      )}

      <section aria-labelledby="passkeys-title">
        <h3 id="passkeys-title">Passkeys</h3>
        <Passkeys />
      </section>

      <section aria-labelledby="sessions-title">
        <h3 id="sessions-title">Where you are signed in</h3>
        <Sessions />
      </section>

      <section aria-labelledby="codes-section-title">
        <h3 id="codes-section-title">Recovery codes</h3>
        <NewCodes />
      </section>

      <section aria-labelledby="events-title">
        <h3 id="events-title">Recent security events</h3>
        <SecurityEvents />
      </section>

      <section aria-labelledby="data-section-title">
        <h3 id="data-section-title">Your data</h3>
        <YourData />
      </section>

      <section aria-labelledby="delete-title">
        <h3 id="delete-title">Delete account</h3>
        <DeleteAccount username={user.username} />
      </section>
    </section>
  );
}
