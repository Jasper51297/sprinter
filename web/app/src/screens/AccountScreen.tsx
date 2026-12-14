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
import { t, type Key } from '../i18n/index.ts';
import { Trans } from '../i18n/react.tsx';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

const LABEL = /^[^\p{Cc}]{1,60}$/u;

/** A passkey name as shown: without invisible formatting characters. */
export function shownLabel(label: string): string {
  return label.replace(/\p{Cf}/gu, '') || t('account.passkeys.unnamed');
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
          : t('account.notDone', { reason: failureText(e) }),
      );
    } finally {
      setBusy(false);
    }
  };

  const add = (e: FormEvent): void => {
    e.preventDefault();
    const label = newLabel.trim();
    if (label !== '' && !LABEL.test(label)) {
      setMessage(t('account.passkeys.nameTooLong'));
      return;
    }
    void act(async () => {
      const added = await account.addPasskey(label || null);
      setNewLabel('');
      return t('account.passkeys.added', { name: shownLabel(added.label) });
    });
  };

  const rename = (e: FormEvent, id: string): void => {
    e.preventDefault();
    const label = renameText.trim();
    if (!LABEL.test(label)) {
      setMessage(t('account.passkeys.nameLength'));
      return;
    }
    void act(async () => {
      await account.renamePasskey(id, label);
      setRenaming(null);
      return t('account.passkeys.renamed', { name: label });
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
    return <p role="status">{t('account.loading')}</p>;
  }
  return (
    <>
      <ul className="item-list" aria-label={t('account.passkeys.list')}>
        {list.map((p) => (
          <li key={p.id} className="item">
            <strong>{shownLabel(p.label)}</strong>
            <span className="sub">
              {t('account.passkeys.details', {
                added: formatDay(p.createdAt),
                lastUsed:
                  p.lastUsedAt === null
                    ? t('account.passkeys.never')
                    : formatDateTime(p.lastUsedAt),
                where: p.synced ? t('account.passkeys.synced') : t('account.passkeys.oneDevice'),
              })}
            </span>
            {renaming === p.id ? (
              <form className="inline-form" onSubmit={(e) => rename(e, p.id)} noValidate>
                <label className="field">
                  <span>{t('account.passkeys.newName', { name: shownLabel(p.label) })}</span>
                  <input
                    maxLength={60}
                    value={renameText}
                    onChange={(e) => setRenameText(e.target.value)}
                  />
                </label>
                <div className="actions">
                  <button type="submit" className="button primary" disabled={busy}>
                    {t('account.passkeys.saveName')}
                  </button>
                  <button type="button" className="button subtle" onClick={() => setRenaming(null)}>
                    {t('account.cancel')}
                  </button>
                </div>
              </form>
            ) : removing === p.id ? (
              <div
                className="actions"
                role="group"
                aria-label={t('account.passkeys.removeQuestion', { name: shownLabel(p.label) })}
              >
                <button
                  type="button"
                  className="button primary"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await account.removePasskey(p.id);
                      setRemoving(null);
                      return t('account.passkeys.removed', { name: shownLabel(p.label) });
                    })
                  }
                >
                  {t('account.passkeys.removeNamed', { name: shownLabel(p.label) })}
                </button>
                <button type="button" className="button subtle" onClick={() => setRemoving(null)}>
                  {t('account.passkeys.keep')}
                </button>
              </div>
            ) : (
              <div className="actions">
                <button
                  type="button"
                  className="button subtle"
                  aria-label={t('account.passkeys.renameNamed', { name: shownLabel(p.label) })}
                  onClick={() => {
                    setRenaming(p.id);
                    setRenameText(shownLabel(p.label));
                  }}
                >
                  {t('account.passkeys.rename')}
                </button>
                {list.length > 1 && (
                  <button
                    type="button"
                    className="button subtle"
                    aria-label={t('account.passkeys.removeNamed', { name: shownLabel(p.label) })}
                    onClick={() => setRemoving(p.id)}
                  >
                    {t('account.passkeys.remove')}
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {list.length === 1 && <p className="sub">{t('account.passkeys.onlyOne')}</p>}
      {list.length >= ACCOUNT_LIMITS.maxPasskeys ? (
        <p className="sub">{t('account.passkeys.limit', { max: ACCOUNT_LIMITS.maxPasskeys })}</p>
      ) : (
        <form className="inline-form" onSubmit={add} noValidate>
          <label className="field">
            <span>{t('account.passkeys.newLabel')}</span>
            <input
              maxLength={60}
              value={newLabel}
              placeholder={t('account.passkeys.example')}
              onChange={(e) => setNewLabel(e.target.value)}
            />
          </label>
          <button type="submit" className="button subtle" disabled={busy}>
            {t('account.passkeys.add')}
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
      setMessage(t('account.notDone', { reason: failureText(e) }));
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
    return <p role="status">{t('account.loading')}</p>;
  }
  const others = list.filter((s) => !s.current);
  return (
    <>
      <ul className="item-list" aria-label={t('account.sessions.title')}>
        {list.map((s) => (
          <li key={s.id} className="item">
            <strong>
              {s.current ? t('account.sessions.thisBrowser') : t('account.sessions.other')}
            </strong>
            <span className="sub">
              {t(s.recoveryOnly ? 'account.sessions.detailsRecovery' : 'account.sessions.details', {
                created: formatDateTime(s.createdAt),
                lastUsed: formatDateTime(s.lastUsedAt),
                ends: formatDay(s.expiresAt),
              })}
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
                      return t('account.sessions.endedOne');
                    })
                  }
                >
                  {t('account.sessions.signOutThere')}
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
              return t('account.sessions.endedOthers');
            })
          }
        >
          {t('account.sessions.signOutOthers')}
        </button>
      )}
      <p className="sub">{t('account.sessions.cap', { max: ACCOUNT_LIMITS.maxSessions })}</p>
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
      setMessage(t('account.notDone', { reason: failureText(e) }));
    } finally {
      setBusy(false);
    }
  };
  if (codes !== null) {
    return <RecoveryCodes codes={codes} onSaved={() => setCodes(null)} />;
  }
  return (
    <>
      <p className="sub">{t('account.codes.about')}</p>
      {confirming ? (
        <div className="actions" role="group" aria-label={t('account.codes.ask')}>
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void make()}
          >
            {t('account.codes.confirm')}
          </button>
          <button type="button" className="button subtle" onClick={() => setConfirming(false)}>
            {t('account.cancel')}
          </button>
        </div>
      ) : (
        <button type="button" className="button subtle" onClick={() => setConfirming(true)}>
          {t('account.codes.new')}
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

const EVENT_TEXT = {
  'account.created': 'account.event.accountCreated',
  'account.claimed': 'account.event.accountClaimed',
  'account.disabled': 'account.event.accountDisabled',
  'account.enabled': 'account.event.accountEnabled',
  'role.granted': 'account.event.roleGranted',
  'role.revoked': 'account.event.roleRevoked',
  'passkey.added': 'account.event.passkeyAdded',
  'passkey.renamed': 'account.event.passkeyRenamed',
  'passkey.removed': 'account.event.passkeyRemoved',
  'recovery.code-used': 'account.event.recoveryCodeUsed',
  'recovery.link-used': 'account.event.recoveryLinkUsed',
  'recovery.codes-replaced': 'account.event.recoveryCodesReplaced',
  'link.recovery-created': 'account.event.recoveryLinkCreated',
  'link.revoked': 'account.event.linkRevoked',
  'session.ended': 'account.event.sessionEnded',
  'sessions.ended': 'account.event.sessionsEnded',
} as const satisfies Partial<Record<AccountEvent['action'], Key>>;

type EventKey = (typeof EVENT_TEXT)[keyof typeof EVENT_TEXT];

const ACTOR_TEXT = {
  you: 'account.actor.you',
  admin: 'account.actor.admin',
  system: 'account.actor.system',
} as const satisfies Record<AccountEvent['actor'], Key>;

/** Actions whose wording already says who acted: the server names the admin who created a
 * recovery link as the actor of its use. */
const SAYS_WHO: ReadonlySet<AccountEvent['action']> = new Set(['recovery.link-used']);

function eventText(e: AccountEvent): string {
  // An action this app version does not know is shown by its code.
  const key = (EVENT_TEXT as Partial<Record<string, EventKey>>)[e.action];
  const text = key === undefined ? e.action : t(key);
  return SAYS_WHO.has(e.action)
    ? text
    : t('account.event.withActor', { event: text, actor: t(ACTOR_TEXT[e.actor]) });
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
      <p className="sub">{t('account.events.about')}</p>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {events === null ? (
        error === null && <p role="status">{t('account.loading')}</p>
      ) : events.length === 0 ? (
        <p className="sub">{t('account.events.none')}</p>
      ) : (
        <ul className="item-list" aria-label={t('account.events.list')}>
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
          {t('account.events.older')}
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
      setMessage(t('account.data.exported', { count: data.outcomes.length }));
    } catch (e) {
      setMessage(t('account.data.notExported', { reason: failureText(e) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <p className="sub">
        <Trans
          k="account.data.about"
          params={{ privacy: <a href={href({ name: 'privacy' })}>{t('account.data.privacy')}</a> }}
        />
      </p>
      <button
        type="button"
        className="button subtle"
        disabled={busy}
        onClick={() => void exportAll()}
      >
        {t('account.data.export')}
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
      setMessage(t('account.delete.mismatch'));
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await app.account.deleteAccount(typed.trim());
      await app.accountDeleted();
    } catch (err) {
      setMessage(t('account.delete.notDeleted', { reason: failureText(err) }));
      setBusy(false);
    }
  };
  return (
    <form onSubmit={(e) => void remove(e)} noValidate>
      <p className="sub">{t('account.delete.about')}</p>
      <label className="field">
        <span>{t('account.delete.typeUsername', { username: props.username })}</span>
        <input
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
        />
      </label>
      <button type="submit" className="button danger" disabled={busy}>
        {t('account.delete.button')}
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
        <h2 id="account-title">{t('account.title')}</h2>
        <p role="alert">{app.server.error ?? t('account.unreachable')}</p>
      </section>
    );
  }
  return (
    <section className="screen account-screen" aria-labelledby="account-title">
      <h2 id="account-title">{t('account.title')}</h2>
      <p>
        <Trans
          k={user.role === 'admin' ? 'account.signedInAsAdmin' : 'account.signedInAs'}
          params={{
            username: <strong>{user.username}</strong>,
            created: formatDay(user.createdAt),
          }}
        />
      </p>
      <button
        type="button"
        className="button subtle"
        onClick={() => {
          setSignOutError(null);
          app
            .signOut()
            .catch((e: unknown) =>
              setSignOutError(t('account.notSignedOut', { reason: failureText(e) })),
            );
        }}
      >
        {t('account.signOut')}
      </button>
      {signOutError !== null && (
        <p className="error" role="alert">
          {signOutError}
        </p>
      )}

      <section aria-labelledby="passkeys-title">
        <h3 id="passkeys-title">{t('account.passkeys.title')}</h3>
        <Passkeys />
      </section>

      <section aria-labelledby="sessions-title">
        <h3 id="sessions-title">{t('account.sessions.title')}</h3>
        <Sessions />
      </section>

      <section aria-labelledby="codes-section-title">
        <h3 id="codes-section-title">{t('account.codes.title')}</h3>
        <NewCodes />
      </section>

      <section aria-labelledby="events-title">
        <h3 id="events-title">{t('account.events.title')}</h3>
        <SecurityEvents />
      </section>

      <section aria-labelledby="data-section-title">
        <h3 id="data-section-title">{t('account.data.title')}</h3>
        <YourData />
      </section>

      <section aria-labelledby="delete-title">
        <h3 id="delete-title">{t('account.delete.title')}</h3>
        <DeleteAccount username={user.username} />
      </section>
    </section>
  );
}
