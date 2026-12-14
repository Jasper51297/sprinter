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
import { localeTag, t, type Key } from '../i18n/index.ts';
import { linkUrl } from '../routes.ts';
import { useApp } from '../state.tsx';

const AUDIT_TEXT = {
  'account.claimed': 'admin.audit.accountClaimed',
  'account.created': 'admin.audit.accountCreated',
  'account.deleted': 'admin.audit.accountDeleted',
  'account.deleted-inactive': 'admin.audit.accountDeletedInactive',
  'account.disabled': 'admin.audit.accountDisabled',
  'account.enabled': 'admin.audit.accountEnabled',
  'role.granted': 'admin.audit.roleGranted',
  'role.revoked': 'admin.audit.roleRevoked',
  'passkey.added': 'admin.audit.passkeyAdded',
  'passkey.renamed': 'admin.audit.passkeyRenamed',
  'passkey.removed': 'admin.audit.passkeyRemoved',
  'session.ended': 'admin.audit.sessionEnded',
  'sessions.ended': 'admin.audit.sessionsEnded',
  'recovery.code-used': 'admin.audit.recoveryCodeUsed',
  'recovery.link-used': 'admin.audit.recoveryLinkUsed',
  'recovery.codes-replaced': 'admin.audit.recoveryCodesReplaced',
  'link.recovery-created': 'admin.audit.recoveryLinkCreated',
  'link.invite-created': 'admin.audit.inviteLinkCreated',
  'link.revoked': 'admin.audit.linkRevoked',
  'sign-up.settings-changed': 'admin.audit.signUpChanged',
  'admin.accounts-listed': 'admin.audit.accountsListed',
  'admin.links-listed': 'admin.audit.linksListed',
  'admin.audit-read': 'admin.audit.auditRead',
  'admin.sign-up-read': 'admin.audit.signUpRead',
} as const satisfies Record<AuditEntry['action'], Key>;

type AuditKey = (typeof AUDIT_TEXT)[keyof typeof AUDIT_TEXT];

/** An audit action in words; one this app version does not know is shown by its code. */
function auditText(action: string): string {
  const key = (AUDIT_TEXT as Partial<Record<string, AuditKey>>)[action];
  return key === undefined ? action : t(key);
}

/** How long a new invite link is valid, in days. */
const INVITE_DAYS: readonly number[] = [1, 7, 30];

function who(name: string | null, id: string | null): string {
  if (name !== null) {
    return name;
  }
  return id === null ? t('admin.who.server') : t('admin.who.deleted');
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
    <div className="item new-link" role="group" aria-label={t('admin.newLink.label')}>
      <strong>
        {link.kind === 'invite' ? t('admin.newLink.invite') : t('admin.newLink.recovery')}
      </strong>
      <p className="sub">{t('admin.newLink.once', { until: formatDateTime(link.expiresAt) })}</p>
      {url === null ? (
        <p className="error" role="alert">
          {t('admin.newLink.unusable')}
        </p>
      ) : (
        <input
          readOnly
          aria-label={t('admin.newLink.address')}
          value={url}
          onFocus={(e) => e.target.select()}
        />
      )}
      <div className="actions">
        <button
          type="button"
          className="button subtle"
          disabled={url === null}
          onClick={() =>
            void navigator.clipboard.writeText(url ?? '').then(
              () => setCopied(t('admin.newLink.copied')),
              () => setCopied(t('admin.newLink.copyRefused')),
            )
          }
        >
          {t('admin.newLink.copy')}
        </button>
        <button type="button" className="button subtle" onClick={props.onDone}>
          {t('admin.newLink.done')}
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
  const username = props.account.username;
  const [question, yes]: [string, string] = (() => {
    switch (props.action) {
      case 'disable':
        return [
          t('admin.confirm.disable.question', { username }),
          t('admin.confirm.disable.yes', { username }),
        ];
      case 'grant':
        return [
          t('admin.confirm.grant.question', { username }),
          t('admin.confirm.grant.yes', { username }),
        ];
      case 'revoke':
        return [
          t('admin.confirm.revoke.question', { username }),
          t('admin.confirm.revoke.yes', { username }),
        ];
      case 'recovery':
        return [
          t('admin.confirm.recovery.question', { username }),
          t('admin.confirm.recovery.yes'),
        ];
      case 'delete':
        return [
          t('admin.confirm.delete.question', { username }),
          t('admin.confirm.delete.yes', { username }),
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
        {t('admin.cancel')}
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
      setMessage(t('admin.notDone', { reason: failureText(e) }));
    } finally {
      setBusy(false);
    }
  };

  /** Does a confirmed action; the answer is the message to show. */
  const perform = async (a: AdminAccount, action: RowAction): Promise<string> => {
    const username = a.username;
    switch (action) {
      case 'disable':
        await admin.setDisabled(a.id, true);
        return t('admin.done.disabled', { username });
      case 'grant':
        await admin.setRole(a.id, 'admin');
        return t('admin.done.granted', { username });
      case 'revoke':
        await admin.setRole(a.id, 'user');
        return t('admin.done.revoked', { username });
      case 'recovery':
        props.onLink(await admin.recoveryLink(a.id));
        return t('admin.done.recovery', { username });
      case 'delete':
        await admin.deleteAccount(a.id);
        return t('admin.done.deleted', { username });
    }
  };

  if (error !== null) {
    return (
      <div>
        <p className="error" role="alert">
          {error}
        </p>
        <button type="button" className="button subtle" onClick={() => void load()}>
          {t('admin.tryAgain')}
        </button>
      </div>
    );
  }
  if (list === null) {
    return <p role="status">{t('admin.loading')}</p>;
  }
  return (
    <>
      <p className="sub">{t('admin.accounts.count', { count: list.length })}</p>
      <ul className="item-list" aria-label={t('admin.accounts.title')}>
        {list.map((a) => (
          <li key={a.id} className="item">
            <strong>
              {a.username}
              {a.role === 'admin' && <span className="tag">{t('admin.tag.admin')}</span>}
              {a.disabled && <span className="tag">{t('admin.tag.disabled')}</span>}
              {a.id === me && <span className="tag">{t('admin.tag.you')}</span>}
            </strong>
            <span className="sub">
              {t('admin.accounts.details', {
                created: formatDay(a.createdAt),
                lastUsed: formatDay(a.lastSeenAt),
                outcomes: t('admin.accounts.outcomes', { count: a.outcomes }),
                passkeys: t('admin.accounts.passkeys', { count: a.passkeys }),
                sessions: t('admin.accounts.sessions', { count: a.sessions }),
              })}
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
                    aria-label={t('admin.accounts.enableLabel', { username: a.username })}
                    onClick={() =>
                      void act(async () => {
                        await admin.setDisabled(a.id, false);
                        return t('admin.done.enabled', { username: a.username });
                      })
                    }
                  >
                    {t('admin.accounts.enable')}
                  </button>
                )}
                {a.id !== me && !a.disabled && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={t('admin.accounts.disableLabel', { username: a.username })}
                    onClick={() => setConfirming({ id: a.id, action: 'disable' })}
                  >
                    {t('admin.accounts.disable')}
                  </button>
                )}
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={
                      a.role === 'admin'
                        ? t('admin.accounts.removeAdminLabel', { username: a.username })
                        : t('admin.accounts.makeAdminLabel', { username: a.username })
                    }
                    onClick={() =>
                      setConfirming({ id: a.id, action: a.role === 'admin' ? 'revoke' : 'grant' })
                    }
                  >
                    {a.role === 'admin'
                      ? t('admin.accounts.removeAdmin')
                      : t('admin.accounts.makeAdmin')}
                  </button>
                )}
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy}
                  aria-label={t('admin.accounts.recoveryLabel', { username: a.username })}
                  onClick={() => setConfirming({ id: a.id, action: 'recovery' })}
                >
                  {t('admin.accounts.recovery')}
                </button>
                {a.id !== me && (
                  <button
                    type="button"
                    className="button subtle"
                    disabled={busy}
                    aria-label={t('admin.accounts.deleteLabel', { username: a.username })}
                    onClick={() => setConfirming({ id: a.id, action: 'delete' })}
                  >
                    {t('admin.accounts.delete')}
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
 * Disable or delete, in one go, the user accounts never used (no outcomes, no favourites, the
 * introduction not finished) created between two dates (`POST /api/admin/accounts/bulk`;
 * admins are never touched). The list above shows outcomes only, so the question counts the
 * accounts that may match (at most that many); the server's answer says how many it changed.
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
  const run = async (): Promise<void> => {
    if (!valid) {
      return;
    }
    setBusy(true);
    try {
      const done = await app.admin.bulk({ action, createdFrom, createdTo });
      setMessage(
        action === 'disable'
          ? t('admin.bulk.done.disable', { count: done.accounts })
          : t('admin.bulk.done.delete', { count: done.accounts }),
      );
      setAsking(false);
      await props.onDone();
    } catch (err) {
      setMessage(t('admin.notDone', { reason: failureText(err) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="bulk" aria-labelledby="bulk-title">
      <h4 id="bulk-title">{t('admin.bulk.title')}</h4>
      <p className="sub">{t('admin.bulk.about')}</p>
      <fieldset>
        <legend>{t('admin.bulk.what')}</legend>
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
            <span>
              {value === 'disable' ? t('admin.bulk.disableThem') : t('admin.bulk.deleteThem')}
            </span>
          </label>
        ))}
      </fieldset>
      <label className="field">
        <span>{t('admin.bulk.from')}</span>
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label className="field">
        <span>{t('admin.bulk.to')}</span>
        <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      {!valid && (
        <p className="error" role="alert">
          {t('admin.bulk.badRange')}
        </p>
      )}
      {asking ? (
        <div
          className="actions confirm"
          role="group"
          aria-label={
            action === 'disable'
              ? t('admin.bulk.ask.disable', { count: matching })
              : t('admin.bulk.ask.delete', { count: matching })
          }
        >
          <p>
            {action === 'disable'
              ? t('admin.bulk.question.disable', { count: matching, from, to })
              : t('admin.bulk.question.delete', { count: matching, from, to })}
          </p>
          <button
            type="button"
            className="button danger"
            disabled={busy}
            onClick={() => void run()}
          >
            {action === 'disable'
              ? t('admin.bulk.confirm.disable', { count: matching })
              : t('admin.bulk.confirm.delete', { count: matching })}
          </button>
          <button type="button" className="button subtle" onClick={() => setAsking(false)}>
            {t('admin.cancel')}
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="button subtle"
          disabled={!valid || matching === 0}
          onClick={() => setAsking(true)}
        >
          {matching === 0
            ? t('admin.bulk.none')
            : action === 'disable'
              ? t('admin.bulk.start.disable', { count: matching })
              : t('admin.bulk.start.delete', { count: matching })}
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
      setMessage(t('admin.notDone', { reason: failureText(e) }));
    } finally {
      setBusy(false);
    }
  };

  const invite = (e: FormEvent): void => {
    e.preventDefault();
    void act(async () => {
      props.onLink(await admin.invite(hours));
      return t('admin.links.inviteCreated');
    });
  };

  return (
    <>
      <form className="inline-form" onSubmit={invite}>
        <label className="field">
          <span>{t('admin.links.validFor')}</span>
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            {INVITE_DAYS.map((days) => (
              <option key={days} value={days * 24}>
                {t('admin.links.days', { count: days })}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="button subtle" disabled={busy}>
          {t('admin.links.createInvite')}
        </button>
      </form>
      {error !== null ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : list === null ? (
        <p role="status">{t('admin.loading')}</p>
      ) : list.length === 0 ? (
        <p className="sub">{t('admin.links.none')}</p>
      ) : (
        <ul className="item-list" aria-label={t('admin.links.title')}>
          {list.map((l) => (
            <li key={l.id} className="item">
              <strong>
                {l.kind === 'invite'
                  ? t('admin.links.invite')
                  : t('admin.links.recoveryFor', { who: who(l.username, l.accountId) })}
              </strong>
              <span className="sub">
                {l.usedAt === null
                  ? t('admin.links.details', {
                      created: formatDateTime(l.createdAt),
                      until: formatDateTime(l.expiresAt),
                    })
                  : t('admin.links.detailsUsed', {
                      created: formatDateTime(l.createdAt),
                      until: formatDateTime(l.expiresAt),
                      used: formatDateTime(l.usedAt),
                    })}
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
                        return t('admin.links.revoked');
                      })
                    }
                  >
                    {t('admin.links.revoke')}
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

const CAPS = [
  { key: 'perAddressPerHour', label: 'admin.signUp.cap.perAddressPerHour', max: 1000 },
  { key: 'perDay', label: 'admin.signUp.cap.perDay', max: 10_000 },
  { key: 'maxAccounts', label: 'admin.signUp.cap.maxAccounts', max: 100_000 },
] as const satisfies readonly { key: CapKey; label: Key; max: number }[];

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
        setMessage(
          t('admin.signUp.capInvalid', {
            label: t(cap.label),
            max: cap.max.toLocaleString(localeTag()),
          }),
        );
        return;
      }
      values[cap.key] = v;
    }
    setBusy(true);
    setMessage(null);
    try {
      show(await admin.setSignUpSettings({ mode, ...values }));
      setMessage(t('admin.signUp.saved'));
    } catch (err) {
      setMessage(t('admin.signUp.notSaved', { reason: failureText(err) }));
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
    return <p role="status">{t('admin.loading')}</p>;
  }
  const hit = (at: number | null): string =>
    at === null ? t('admin.signUp.never') : formatDateTime(at);
  return (
    <form onSubmit={(e) => void save(e)} noValidate>
      <dl className="facts" aria-label={t('admin.signUp.soFar')}>
        <div>
          <dt>{t('admin.signUp.accounts')}</dt>
          <dd>{t('admin.signUp.ofAtMost', { n: settings.accounts, max: settings.maxAccounts })}</dd>
        </div>
        <div>
          <dt>{t('admin.signUp.lastDay')}</dt>
          <dd>
            {t('admin.signUp.ofAtMost', { n: settings.createdLastDay, max: settings.perDay })}
          </dd>
        </div>
        <div>
          <dt>{t('admin.signUp.dailyHit')}</dt>
          <dd>{hit(settings.perDayHitAt)}</dd>
        </div>
        <div>
          <dt>{t('admin.signUp.accountHit')}</dt>
          <dd>{hit(settings.maxAccountsHitAt)}</dd>
        </div>
      </dl>
      <fieldset>
        <legend>{t('admin.signUp.who')}</legend>
        {(
          [
            ['open', 'admin.signUp.mode.open'],
            ['invite', 'admin.signUp.mode.invite'],
            ['closed', 'admin.signUp.mode.closed'],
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
            <span>{t(label)}</span>
          </label>
        ))}
      </fieldset>
      {CAPS.map((cap) => (
        <label key={cap.key} className="field">
          <span>{t(cap.label)}</span>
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
        {t('admin.signUp.save')}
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
    return <p role="status">{t('admin.loading')}</p>;
  }
  return (
    <>
      <ul className="item-list audit" aria-label={t('admin.audit.title')}>
        {entries.map((e) => (
          <li key={e.id} className="item">
            <span>
              <strong>{who(e.actor, e.actorId)}</strong> {auditText(e.action)}
              {e.targetId !== null && e.targetId !== e.actorId
                ? t('admin.audit.target', { target: who(e.target, e.targetId) })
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
          {t('admin.audit.older')}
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
        <h2 id="admin-title">{t('admin.title')}</h2>
        <p>{t('admin.onlyAdmins')}</p>
      </section>
    );
  }
  const onLink = (created: LinkCreated): void => {
    setLink(created);
    setLinksVersion((v) => v + 1);
  };
  return (
    <section className="screen admin-screen" aria-labelledby="admin-title">
      <h2 id="admin-title">{t('admin.title')}</h2>
      <p className="sub">{t('admin.intro')}</p>
      {link !== null && <NewLink link={link} onDone={() => setLink(null)} />}

      <section aria-labelledby="admin-accounts-title">
        <h3 id="admin-accounts-title">{t('admin.accounts.title')}</h3>
        <Accounts onLink={onLink} />
      </section>

      <section aria-labelledby="admin-links-title">
        <h3 id="admin-links-title">{t('admin.links.title')}</h3>
        <Links version={linksVersion} onLink={onLink} />
      </section>

      <section aria-labelledby="admin-sign-up-title">
        <h3 id="admin-sign-up-title">{t('admin.signUp.title')}</h3>
        <SignUp />
      </section>

      <section aria-labelledby="admin-audit-title">
        <h3 id="admin-audit-title">{t('admin.audit.title')}</h3>
        <Audit />
      </section>
    </section>
  );
}
