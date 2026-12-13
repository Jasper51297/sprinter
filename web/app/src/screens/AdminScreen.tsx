/**
 * The admin screen (`#/admin`, admins only): accounts, invite and recovery links, the sign-up
 * mode and caps, and the audit log (decision D20).
 *
 * It shows account metadata only (username, role, created, last day of use, disabled, and the
 * number of outcomes, passkeys and sessions), never journeys or outcomes. Every admin request
 * needs a passkey check within the last 5 minutes; the step-up dialog asks for one when the
 * server does, so the first visit asks once. A new link is shown once, as a full address to
 * send; the server keeps only its hash.
 */
import type {
  AdminAccount,
  AuditEntry,
  LinkCreated,
  LinkView,
  SignUpSettings,
} from '@sprinter/contracts';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { failureText } from '../engine/http.ts';
import { formatDateTime, formatDay } from '../domain/time.ts';
import { linkUrl } from '../routes.ts';
import { useApp } from '../state.tsx';

const AUDIT_TEXT: Readonly<Record<AuditEntry['action'], string>> = {
  'account.claimed': 'claimed the admin account',
  'account.created': 'created an account',
  'account.deleted': 'deleted an account',
  'account.deleted-inactive': 'deleted an inactive account',
  'account.disabled': 'disabled an account',
  'account.enabled': 'enabled an account',
  'role.granted': 'made an account admin',
  'role.revoked': 'removed admin from an account',
  'passkey.added': 'added a passkey',
  'passkey.removed': 'removed a passkey',
  'recovery.code-used': 'used a recovery code',
  'recovery.link-used': 'used a recovery link',
  'recovery.codes-replaced': 'made new recovery codes',
  'link.recovery-created': 'created a recovery link',
  'link.invite-created': 'created an invite link',
  'link.revoked': 'revoked a link',
  'sign-up.settings-changed': 'changed the sign-up settings',
  'admin.accounts-listed': 'viewed the accounts',
  'admin.links-listed': 'viewed the links',
  'admin.audit-read': 'read the audit log',
  'admin.sign-up-read': 'viewed the sign-up settings',
};

const INVITE_HOURS: readonly { hours: number; label: string }[] = [
  { hours: 24, label: '1 day' },
  { hours: 7 * 24, label: '7 days' },
  { hours: 30 * 24, label: '30 days' },
];

function who(name: string | null, id: string | null): string {
  if (name !== null) {
    return name;
  }
  return id === null ? 'the server' : 'a deleted account';
}

/** A link, shown once: its full address, a copy button, its expiry. */
function NewLink(props: { readonly link: LinkCreated; readonly onDone: () => void }) {
  const { link } = props;
  const url = linkUrl(link.kind, link.token);
  const [copied, setCopied] = useState<string | null>(null);
  return (
    <div className="item new-link" role="group" aria-label="New link">
      <strong>{link.kind === 'invite' ? 'Invite link' : 'Recovery link'}</strong>
      <p className="sub">
        Shown only now. Send it over a channel you trust; it works once, until{' '}
        {formatDateTime(link.expiresAt)}.
      </p>
      <input readOnly aria-label="Link address" value={url} onFocus={(e) => e.target.select()} />
      <div className="actions">
        <button
          type="button"
          className="button subtle"
          onClick={() =>
            void navigator.clipboard.writeText(url).then(
              () => setCopied('Copied.'),
              () => setCopied('Copying is not allowed here: select the address and copy it.'),
            )
          }
        >
          Copy link
        </button>
        <button type="button" className="button subtle" onClick={props.onDone}>
          Done
        </button>
      </div>
      {copied !== null && (
        <p className="sub" role="status">
          {copied}
        </p>
      )}
    </div>
  );
}

function Accounts(props: { readonly onLink: (link: LinkCreated) => void }) {
  const app = useApp();
  const admin = app.admin;
  const me = app.user?.id ?? null;
  const [list, setList] = useState<AdminAccount[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (): Promise<void> =>
      admin.accounts().then(
        (found) => {
          setList(found);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [admin],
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
      setMessage(`Not done: ${failureText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  if (error !== null) {
    return (
      <div>
        <p className="error" role="alert">
          {error}
        </p>
        <button type="button" className="button subtle" onClick={() => void load()}>
          Try again
        </button>
      </div>
    );
  }
  if (list === null) {
    return <p role="status">Loading…</p>;
  }
  return (
    <>
      <p className="sub">{list.length} account(s), newest first.</p>
      <ul className="item-list" aria-label="Accounts">
        {list.map((a) => (
          <li key={a.id} className="item">
            <strong>
              {a.username}
              {a.role === 'admin' && <span className="tag">admin</span>}
              {a.disabled && <span className="tag">disabled</span>}
              {a.id === me && <span className="tag">you</span>}
            </strong>
            <span className="sub">
              Created {formatDay(a.createdAt)} · last used {formatDay(a.lastSeenAt)} · {a.outcomes}{' '}
              outcome(s) · {a.passkeys} passkey(s) · {a.sessions} session(s)
            </span>
            {deleting === a.id ? (
              <div className="actions" role="group" aria-label={`Delete ${a.username}?`}>
                <button
                  type="button"
                  className="button danger"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await admin.deleteAccount(a.id);
                      setDeleting(null);
                      return `${a.username} and all its data are deleted.`;
                    })
                  }
                >
                  Delete {a.username} and all its data
                </button>
                <button type="button" className="button subtle" onClick={() => setDeleting(null)}>
                  Cancel
                </button>
              </div>
            ) : (
              <div className="actions">
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`${a.disabled ? 'Enable' : 'Disable'} ${a.username}`}
                    onClick={() =>
                      void act(async () => {
                        await admin.setDisabled(a.id, !a.disabled);
                        return a.disabled
                          ? `${a.username} is enabled.`
                          : `${a.username} is disabled and signed out everywhere.`;
                      })
                    }
                  >
                    {a.disabled ? 'Enable' : 'Disable'}
                  </button>
                )}
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy}
                  aria-label={`${a.role === 'admin' ? 'Remove admin from' : 'Make admin:'} ${a.username}`}
                  onClick={() =>
                    void act(async () => {
                      const role = a.role === 'admin' ? 'user' : 'admin';
                      await admin.setRole(a.id, role);
                      return role === 'admin'
                        ? `${a.username} is an admin.`
                        : `${a.username} is no longer an admin.`;
                    })
                  }
                >
                  {a.role === 'admin' ? 'Remove admin' : 'Make admin'}
                </button>
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy}
                  aria-label={`Recovery link for ${a.username}`}
                  onClick={() =>
                    void act(async () => {
                      props.onLink(await admin.recoveryLink(a.id));
                      return `Recovery link for ${a.username} created.`;
                    })
                  }
                >
                  Recovery link
                </button>
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`Delete ${a.username}`}
                    onClick={() => setDeleting(a.id)}
                  >
                    Delete
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

function Links(props: { readonly version: number; readonly onLink: (link: LinkCreated) => void }) {
  const app = useApp();
  const admin = app.admin;
  const [list, setList] = useState<LinkView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [hours, setHours] = useState(7 * 24);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (): Promise<void> =>
      admin.links().then(
        (found) => {
          setList(found);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [admin],
  );

  useEffect(() => {
    void load();
  }, [load, props.version]);

  const act = async (work: () => Promise<string>): Promise<void> => {
    setBusy(true);
    setMessage(null);
    try {
      setMessage(await work());
      await load();
    } catch (e) {
      setMessage(`Not done: ${failureText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const invite = (e: FormEvent): void => {
    e.preventDefault();
    void act(async () => {
      props.onLink(await admin.invite(hours));
      return 'Invite link created.';
    });
  };

  return (
    <>
      <form className="inline-form" onSubmit={invite}>
        <label className="field">
          <span>Invite link valid for</span>
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            {INVITE_HOURS.map((o) => (
              <option key={o.hours} value={o.hours}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="button subtle" disabled={busy}>
          Create invite link
        </button>
      </form>
      {error !== null ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : list === null ? (
        <p role="status">Loading…</p>
      ) : list.length === 0 ? (
        <p className="sub">No open links.</p>
      ) : (
        <ul className="item-list" aria-label="Links">
          {list.map((l) => (
            <li key={l.id} className="item">
              <strong>
                {l.kind === 'invite' ? 'Invite' : `Recovery for ${who(l.username, l.accountId)}`}
              </strong>
              <span className="sub">
                Created {formatDateTime(l.createdAt)} · until {formatDateTime(l.expiresAt)}
                {l.usedAt === null ? '' : ` · used ${formatDateTime(l.usedAt)}`}
              </span>
              {l.usedAt === null && (
                <div className="actions">
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    onClick={() =>
                      void act(async () => {
                        await admin.revokeLink(l.id);
                        return 'Link revoked.';
                      })
                    }
                  >
                    Revoke
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </>
  );
}

type CapKey = 'perAddressPerHour' | 'perDay' | 'maxAccounts';

const CAPS: readonly { key: CapKey; label: string; max: number }[] = [
  { key: 'perAddressPerHour', label: 'Sign-ups from one address per hour', max: 1000 },
  { key: 'perDay', label: 'Sign-ups per day, all together', max: 10_000 },
  { key: 'maxAccounts', label: 'Accounts at most', max: 100_000 },
];

function SignUp() {
  const app = useApp();
  const admin = app.admin;
  const [settings, setSettings] = useState<SignUpSettings | null>(null);
  const [draft, setDraft] = useState<Record<CapKey, string>>({
    perAddressPerHour: '',
    perDay: '',
    maxAccounts: '',
  });
  const [mode, setMode] = useState<SignUpSettings['mode']>('open');
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const show = useCallback((s: SignUpSettings) => {
    setSettings(s);
    setMode(s.mode);
    setDraft({
      perAddressPerHour: String(s.perAddressPerHour),
      perDay: String(s.perDay),
      maxAccounts: String(s.maxAccounts),
    });
  }, []);

  useEffect(() => {
    admin.signUpSettings().then(show, (e: unknown) => setError(failureText(e)));
  }, [admin, show]);

  const save = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const values = {} as Record<CapKey, number>;
    for (const cap of CAPS) {
      const v = Number(draft[cap.key]);
      if (!Number.isInteger(v) || v < 1 || v > cap.max) {
        setMessage(`${cap.label}: a whole number from 1 to ${cap.max.toLocaleString('en-GB')}.`);
        return;
      }
      values[cap.key] = v;
    }
    setBusy(true);
    setMessage(null);
    try {
      show(await admin.setSignUpSettings({ mode, ...values }));
      setMessage('Sign-up settings saved.');
    } catch (err) {
      setMessage(`Not saved: ${failureText(err)}`);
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
  if (settings === null) {
    return <p role="status">Loading…</p>;
  }
  return (
    <form onSubmit={(e) => void save(e)} noValidate>
      <fieldset>
        <legend>Who can sign up</legend>
        {(
          [
            ['open', 'Anyone with the address'],
            ['invite', 'Only with an invite link'],
            ['closed', 'Nobody'],
          ] as const
        ).map(([value, label]) => (
          <label key={value} className="radio">
            <input
              type="radio"
              name="sign-up-mode"
              value={value}
              checked={mode === value}
              onChange={() => setMode(value)}
            />
            <span>{label}</span>
          </label>
        ))}
      </fieldset>
      {CAPS.map((cap) => (
        <label key={cap.key} className="field">
          <span>{cap.label}</span>
          <input
            type="number"
            inputMode="numeric"
            min={1}
            max={cap.max}
            step={1}
            value={draft[cap.key]}
            onChange={(e) => setDraft((d) => ({ ...d, [cap.key]: e.target.value }))}
          />
        </label>
      ))}
      <button type="submit" className="button primary" disabled={busy}>
        Save sign-up settings
      </button>
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </form>
  );
}

function Audit() {
  const app = useApp();
  const admin = app.admin;
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (before: number | null): Promise<void> =>
      admin.audit(before).then(
        (page) => {
          setEntries((old) =>
            before === null || old === null ? page.entries : [...old, ...page.entries],
          );
          setNext(page.nextBefore);
          setError(null);
        },
        (e: unknown) => setError(failureText(e)),
      ),
    [admin],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  const older = (before: number): void => {
    setBusy(true);
    void load(before).finally(() => setBusy(false));
  };

  if (error !== null && entries === null) {
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  }
  if (entries === null) {
    return <p role="status">Loading…</p>;
  }
  return (
    <>
      <ul className="item-list audit" aria-label="Audit log">
        {entries.map((e) => (
          <li key={e.id} className="item">
            <span>
              <strong>{who(e.actor, e.actorId)}</strong> {AUDIT_TEXT[e.action] ?? e.action}
              {e.targetId !== null && e.targetId !== e.actorId
                ? `: ${who(e.target, e.targetId)}`
                : ''}
            </span>
            <span className="sub">{formatDateTime(e.at)}</span>
          </li>
        ))}
      </ul>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {next !== null && (
        <button type="button" className="button subtle" disabled={busy} onClick={() => older(next)}>
          Older entries
        </button>
      )}
    </>
  );
}

export function AdminScreen() {
  const app = useApp();
  const [link, setLink] = useState<LinkCreated | null>(null);
  const [linksVersion, setLinksVersion] = useState(0);
  if (app.user?.role !== 'admin') {
    return (
      <section className="screen" aria-labelledby="admin-title">
        <h2 id="admin-title">Admin</h2>
        <p>Only an admin of this Sprinter server can open this screen.</p>
      </section>
    );
  }
  const onLink = (created: LinkCreated): void => {
    setLink(created);
    setLinksVersion((v) => v + 1);
  };
  return (
    <section className="screen admin-screen" aria-labelledby="admin-title">
      <h2 id="admin-title">Admin</h2>
      <p className="sub">
        Account details only: outcomes and journeys stay private. Every admin action is in the audit
        log.
      </p>
      {link !== null && <NewLink link={link} onDone={() => setLink(null)} />}

      <section aria-labelledby="admin-accounts-title">
        <h3 id="admin-accounts-title">Accounts</h3>
        <Accounts onLink={onLink} />
      </section>

      <section aria-labelledby="admin-links-title">
        <h3 id="admin-links-title">Links</h3>
        <Links version={linksVersion} onLink={onLink} />
      </section>

      <section aria-labelledby="admin-sign-up-title">
        <h3 id="admin-sign-up-title">Sign-up</h3>
        <SignUp />
      </section>

      <section aria-labelledby="admin-audit-title">
        <h3 id="admin-audit-title">Audit log</h3>
        <Audit />
      </section>
    </section>
  );
}
