/**
 * The admin screen (`#/admin`, admins only): accounts, invite and recovery links, the sign-up
 * mode and caps (with how close sign-up is to them), disabling or deleting accounts without
 * outcomes in one go, and the audit log (decision D20).
 *
 * It shows account metadata only (username, role, created, last day of use, disabled, and the
 * number of outcomes, passkeys and sessions), never journeys or outcomes. Every admin request
 * needs a passkey check within the last 5 minutes; the step-up dialog asks for one when the
 * server does, so the first visit asks once. Disabling, deleting, making or removing an admin and
 * creating a recovery link each ask once more; your own row has no Disable, Delete or Remove
 * admin. A new link is shown once, as a full address to send; the server keeps only its hash.
 */
import type {
  AdminAccount,
  AuditEntry,
  BulkAction,
  LinkCreated,
  LinkView,
  SignUpSettings,
  SignUpView,
} from '@sprinter/contracts';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { failureText } from '../engine/http.ts';
import { amsterdamDate, amsterdamToEpoch, formatDateTime, formatDay } from '../domain/time.ts';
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
  'passkey.renamed': 'renamed a passkey',
  'passkey.removed': 'removed a passkey',
  'session.ended': 'signed out a session',
  'sessions.ended': 'signed out the other sessions',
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
  let url: string | null = null;
  try {
    url = linkUrl(link.kind, link.token);
  } catch {
    url = null; // a token without the server's shape: never shown
  }
  const [copied, setCopied] = useState<string | null>(null);
  return (
    <div className="item new-link" role="group" aria-label="New link">
      <strong>{link.kind === 'invite' ? 'Invite link' : 'Recovery link'}</strong>
      <p className="sub">
        Shown only now. Send it over a channel you trust; it works once, until{' '}
        {formatDateTime(link.expiresAt)}.
      </p>
      {url === null ? (
        <p className="error" role="alert">
          The server sent a link the app cannot use. Create a new one.
        </p>
      ) : (
        <input readOnly aria-label="Link address" value={url} onFocus={(e) => e.target.select()} />
      )}
      <div className="actions">
        <button
          type="button"
          className="button subtle"
          disabled={url === null}
          onClick={() =>
            void navigator.clipboard.writeText(url ?? '').then(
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

type RowAction = 'disable' | 'grant' | 'revoke' | 'recovery' | 'delete';

interface Confirming {
  readonly id: string;
  readonly action: RowAction;
}

/** The question asked before an action on an account, and its two answers. */
function ConfirmRow(props: {
  readonly account: AdminAccount;
  readonly action: RowAction;
  readonly busy: boolean;
  readonly onConfirm: () => void;
  readonly onCancel: () => void;
}) {
  const u = props.account.username;
  const [question, yes]: [string, string] = (() => {
    switch (props.action) {
      case 'disable':
        return [
          `Disable ${u}? It is signed out everywhere and cannot sign in until it is enabled.`,
          `Disable ${u}`,
        ];
      case 'grant':
        return [
          `Make ${u} an admin? An admin manages every account, invite and recovery link, and the sign-up settings, and can recover any account.`,
          `Make ${u} an admin`,
        ];
      case 'revoke':
        return [
          `Remove admin from ${u}? ${u} keeps the account as a user.`,
          `Remove admin from ${u}`,
        ];
      case 'recovery':
        return [
          `Create a recovery link for ${u}? Whoever opens it can add a passkey to ${u}'s account and sign in to it. ${u} sees its use in their security events.`,
          'Create the recovery link',
        ];
      case 'delete':
        return [
          `Delete ${u} and all its data? This cannot be undone.`,
          `Delete ${u} and all its data`,
        ];
    }
  })();
  return (
    <div className="actions confirm" role="group" aria-label={question}>
      <p>{question}</p>
      <button
        type="button"
        className={
          props.action === 'delete' || props.action === 'disable'
            ? 'button danger'
            : 'button primary'
        }
        disabled={props.busy}
        onClick={props.onConfirm}
      >
        {yes}
      </button>
      <button type="button" className="button subtle" onClick={props.onCancel}>
        Cancel
      </button>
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
  const [confirming, setConfirming] = useState<Confirming | null>(null);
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

  /** Does a confirmed action; the answer is the message to show. */
  const perform = async (a: AdminAccount, action: RowAction): Promise<string> => {
    switch (action) {
      case 'disable':
        await admin.setDisabled(a.id, true);
        return `${a.username} is disabled and signed out everywhere.`;
      case 'grant':
        await admin.setRole(a.id, 'admin');
        return `${a.username} is an admin.`;
      case 'revoke':
        await admin.setRole(a.id, 'user');
        return `${a.username} is no longer an admin.`;
      case 'recovery':
        props.onLink(await admin.recoveryLink(a.id));
        return `Recovery link for ${a.username} created.`;
      case 'delete':
        await admin.deleteAccount(a.id);
        return `${a.username} and all its data are deleted.`;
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
            {confirming?.id === a.id ? (
              <ConfirmRow
                account={a}
                action={confirming.action}
                busy={busy}
                onCancel={() => setConfirming(null)}
                onConfirm={() =>
                  void act(async () => {
                    const done = await perform(a, confirming.action);
                    setConfirming(null);
                    return done;
                  })
                }
              />
            ) : (
              <div className="actions">
                {a.id !== me && a.disabled && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`Enable ${a.username}`}
                    onClick={() =>
                      void act(async () => {
                        await admin.setDisabled(a.id, false);
                        return `${a.username} is enabled.`;
                      })
                    }
                  >
                    Enable
                  </button>
                )}
                {a.id !== me && !a.disabled && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`Disable ${a.username}`}
                    onClick={() => setConfirming({ id: a.id, action: 'disable' })}
                  >
                    Disable
                  </button>
                )}
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`${a.role === 'admin' ? 'Remove admin from' : 'Make admin:'} ${a.username}`}
                    onClick={() =>
                      setConfirming({ id: a.id, action: a.role === 'admin' ? 'revoke' : 'grant' })
                    }
                  >
                    {a.role === 'admin' ? 'Remove admin' : 'Make admin'}
                  </button>
                )}
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy}
                  aria-label={`Recovery link for ${a.username}`}
                  onClick={() => setConfirming({ id: a.id, action: 'recovery' })}
                >
                  Recovery link
                </button>
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={`Delete ${a.username}`}
                    onClick={() => setConfirming({ id: a.id, action: 'delete' })}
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
      <Bulk accounts={list} onDone={load} />
    </>
  );
}

/** 'YYYY-MM-DD' of an Amsterdam date, for a date field. */
function dateValue(epoch: number): string {
  const d = amsterdamDate(epoch);
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`;
}

/** The start of an Amsterdam date ('YYYY-MM-DD'), plus `days` days; null for a bad value. */
function dayStart(value: string, days = 0): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (m === null) {
    return null;
  }
  return amsterdamToEpoch(Number(m[1]), Number(m[2]), Number(m[3]) + days, 0, 0);
}

/**
 * Disable or delete, in one go, the user accounts without outcomes created between two dates
 * (`POST /api/admin/accounts/bulk`; admins are never touched). The question before it counts
 * the accounts in the list above that match; the server's answer says how many it changed.
 */
function Bulk(props: {
  readonly accounts: readonly AdminAccount[];
  readonly onDone: () => Promise<void>;
}) {
  const app = useApp();
  const today = dateValue(app.now());
  const [action, setAction] = useState<BulkAction['action']>('disable');
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const createdFrom = dayStart(from);
  const createdTo = dayStart(to, 1);
  const valid = createdFrom !== null && createdTo !== null && createdTo > createdFrom;
  const matching = valid
    ? props.accounts.filter(
        (a) =>
          a.role === 'user' &&
          a.outcomes === 0 &&
          a.createdAt >= createdFrom &&
          a.createdAt < createdTo &&
          (action === 'delete' || !a.disabled),
      ).length
    : 0;
  const verb = action === 'disable' ? 'Disable' : 'Delete';
  const run = async (): Promise<void> => {
    if (!valid) {
      return;
    }
    setBusy(true);
    try {
      const done = await app.admin.bulk({ action, createdFrom, createdTo });
      setMessage(`${action === 'disable' ? 'Disabled' : 'Deleted'} ${done.accounts} account(s).`);
      setAsking(false);
      await props.onDone();
    } catch (err) {
      setMessage(`Not done: ${failureText(err)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="bulk" aria-labelledby="bulk-title">
      <h4 id="bulk-title">Accounts without outcomes</h4>
      <p className="sub">
        Disable or delete, in one go, the user accounts created between two dates that have logged
        no outcome (after a burst of sign-ups, for example). Admins are never included.
      </p>
      <fieldset>
        <legend>What to do</legend>
        {(['disable', 'delete'] as const).map((value) => (
          <label key={value} className="radio">
            <input
              type="radio"
              name="bulk-action"
              value={value}
              checked={action === value}
              onChange={() => {
                setAction(value);
                setAsking(false);
              }}
            />
            <span>{value === 'disable' ? 'Disable them' : 'Delete them and their data'}</span>
          </label>
        ))}
      </fieldset>
      <label className="field">
        <span>Created from (date)</span>
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label className="field">
        <span>Created up to and including (date)</span>
        <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      {!valid && (
        <p className="error" role="alert">
          The second date must be on or after the first.
        </p>
      )}
      {asking ? (
        <div
          className="actions confirm"
          role="group"
          aria-label={`${verb} ${matching} account(s)?`}
        >
          <p>
            {verb} {matching} user account(s) without outcomes, created from {from} up to and
            including {to}?{action === 'delete' ? ' This cannot be undone.' : ''}
          </p>
          <button
            type="button"
            className="button danger"
            disabled={busy}
            onClick={() => void run()}
          >
            {verb} {matching} account(s)
          </button>
          <button type="button" className="button subtle" onClick={() => setAsking(false)}>
            Cancel
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="button subtle"
          disabled={!valid || matching === 0}
          onClick={() => setAsking(true)}
        >
          {matching === 0 ? 'No matching accounts' : `${verb} ${matching} account(s)…`}
        </button>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
    </section>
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
  const [settings, setSettings] = useState<SignUpView | null>(null);
  const [draft, setDraft] = useState<Record<CapKey, string>>({
    perAddressPerHour: '',
    perDay: '',
    maxAccounts: '',
  });
  const [mode, setMode] = useState<SignUpSettings['mode']>('open');
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const show = useCallback((s: SignUpView) => {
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
  const hit = (at: number | null): string => (at === null ? 'never' : formatDateTime(at));
  return (
    <form onSubmit={(e) => void save(e)} noValidate>
      <dl className="facts" aria-label="Sign-up so far">
        <div>
          <dt>Accounts</dt>
          <dd>
            {settings.accounts} of at most {settings.maxAccounts}
          </dd>
        </div>
        <div>
          <dt>Created in the last 24 hours</dt>
          <dd>
            {settings.createdLastDay} of at most {settings.perDay}
          </dd>
        </div>
        <div>
          <dt>Daily cap last refused a sign-up</dt>
          <dd>{hit(settings.perDayHitAt)}</dd>
        </div>
        <div>
          <dt>Account cap last refused a sign-up</dt>
          <dd>{hit(settings.maxAccountsHitAt)}</dd>
        </div>
      </dl>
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
        log. A recovery link lets whoever opens it add a passkey to that account and sign in to it;
        the account&apos;s owner sees its use in their security events.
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
