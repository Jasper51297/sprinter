/**
 * The app shell. It first asks the server whether this browser is signed in (`auth.tsx`):
 *
 * - signed out: the sign-in screens (sign in, sign up, recovery, the claim of the first admin
 *   account, the privacy notice), without the bottom navigation;
 * - a recovery session: the screen that registers a new passkey;
 * - signed in, or the server cannot be reached: the header with the server's data ages, the
 *   current screen and the bottom navigation, with the step-up dialog when a request needs a
 *   passkey check.
 *
 * The recovery codes from sign-up or the claim are shown once, before anything else, until
 * "I saved them".
 *
 * - The signed-in screens are keyed by the account's id: when the session turns out to belong
 *   to another account (another tab signed in with it), everything held for the previous one is
 *   dropped and loaded again for the new one.
 * - `AccountHolder` names the signed-in account to the HTTP layer, which sends it with every
 *   request (`X-Sprinter-Account`); it is set before any screen of that account asks anything.
 * - Whenever the server says nobody is signed in (at start, after sign-out, after the session
 *   ended by itself), the latest search and the recent stations are deleted from the phone.
 * - Once the server says it has an admin account, what the single-user app left on the phone
 *   (its device token and edited profiles) is deleted.
 * - An invite or recovery link read from the address (`link.ts`) goes to the sign-up or
 *   recovery screen; opened while signed in, it is dropped.
 * - The first-run walkthrough (`components/Walkthrough.tsx`) opens once when the account's
 *   settings say it was not seen (`GET /api/account/settings`), never in live mode; finishing
 *   or skipping it stores that it was seen. Settings opens it again.
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import type { AccountView, AuthState } from '@sprinter/contracts';
import {
  ACCOUNT_ACTIONS,
  ADMIN_ACTIONS,
  NO_CHANNEL,
  STEP_UP_WAIT_MS,
  useAuth,
  useStepUpPrompt,
  type Auth,
  type AuthChannel,
} from './auth.tsx';
import { AttributionFooter } from './components/AttributionFooter.tsx';
import { BottomNav } from './components/BottomNav.tsx';
import { DataAge } from './components/DataAge.tsx';
import { ErrorBoundary } from './components/ErrorBoundary.tsx';
import { browserOffersInstall, InstallHint } from './components/InstallHint.tsx';
import { RecoveryCodes } from './components/RecoveryCodes.tsx';
import { StepUpDialog } from './components/StepUpDialog.tsx';
import { Walkthrough } from './components/Walkthrough.tsx';
import type { AccountApi, AdminApi, AppEngine, Epoch, OutcomeLog } from './engine/api.ts';
import { watchSession, withStepUp, type SessionEvents } from './engine/session.ts';
import { nowEpoch } from './domain/time.ts';
import { t } from './i18n/index.ts';
import { Trans, useLocale } from './i18n/react.tsx';
import { NO_LINKS, type LinkCapture } from './link.ts';
import { useRoute, type Route } from './routes.ts';
import { AccountScreen } from './screens/AccountScreen.tsx';
import { AdminScreen } from './screens/AdminScreen.tsx';
import { FavouritesScreen } from './screens/FavouritesScreen.tsx';
import { HistoryScreen } from './screens/HistoryScreen.tsx';
import { ItineraryScreen } from './screens/ItineraryScreen.tsx';
import { LiveScreen } from './screens/LiveScreen.tsx';
import { PrivacyScreen } from './screens/PrivacyScreen.tsx';
import { ProfilesScreen } from './screens/ProfilesScreen.tsx';
import { ResultsScreen } from './screens/ResultsScreen.tsx';
import { SearchScreen } from './screens/SearchScreen.tsx';
import { SettingsScreen } from './screens/SettingsScreen.tsx';
import {
  LinkWhileSignedIn,
  RecoveryPasskeyScreen,
  SignedOutScreens,
} from './screens/SignInScreen.tsx';
import { TransferScreen } from './screens/TransferScreen.tsx';
import { AppProvider, useAppState } from './state.tsx';
import type { Store } from './storage/db.ts';

/** "A new version is ready" signal from the service worker (see pwa.ts). */
export interface UpdateSignal {
  subscribe(onChange: () => void): () => void;
  ready(): boolean;
  apply(): void;
}

const NO_UPDATES: UpdateSignal = {
  subscribe: () => () => undefined,
  ready: () => false,
  apply: () => undefined,
};

/** The account the HTTP layer names in every request (`X-Sprinter-Account`). */
export interface AccountHolder {
  get(): string | null;
  set(id: string | null): void;
}

export function accountHolder(): AccountHolder {
  let id: string | null = null;
  return {
    get: () => id,
    set(value) {
      id = value;
    },
  };
}

export interface AppProps {
  readonly engine: AppEngine;
  readonly outcomes: OutcomeLog;
  readonly account: AccountApi;
  readonly admin: AdminApi;
  readonly store: Store;
  readonly now?: () => Epoch;
  readonly updates?: UpdateSignal;
  /** False when the browser has no passkeys (WebAuthn); the sign-in screens say so. */
  readonly passkeysSupported?: boolean;
  /** The invite or recovery link read from the address (`link.ts`). */
  readonly links?: LinkCapture;
  /** Tells the other tabs when the account changes. */
  readonly channel?: AuthChannel;
  /** Set to the signed-in account's id, for the HTTP layer. */
  readonly accountHolder?: AccountHolder;
  /** How long a request waits for a passkey check (tests shorten it). */
  readonly stepUpWaitMs?: number;
  /** True where the iPhone "Add to Home Screen" hint applies (Safari on iOS, not installed). */
  readonly offerInstall?: () => boolean;
}

const NO_HOLDER: AccountHolder = accountHolder();
const LEFTOVERS = ['deviceToken', 'profiles', 'activeProfile'] as const;

function Screen(props: {
  route: Route;
  updateReady: boolean;
  onUpdate: () => void;
  onIntroduction: () => void;
}) {
  const r = props.route;
  switch (r.name) {
    case 'search':
      return <SearchScreen />;
    case 'results':
      return <ResultsScreen />;
    case 'itinerary':
      return <ItineraryScreen group={r.group} index={r.index} />;
    case 'transfer':
      return <TransferScreen group={r.group} index={r.index} leg={r.leg} />;
    case 'live':
      return <LiveScreen group={r.group} index={r.index} leg={r.leg} />;
    case 'history':
      return <HistoryScreen />;
    case 'profiles':
      return <ProfilesScreen />;
    case 'settings':
      return (
        <SettingsScreen
          updateReady={props.updateReady}
          onUpdate={props.onUpdate}
          onIntroduction={props.onIntroduction}
        />
      );
    case 'account':
      return <AccountScreen />;
    case 'admin':
      return <AdminScreen />;
    case 'privacy':
      return <PrivacyScreen />;
    case 'favourites':
      return <FavouritesScreen />;
    case 'signup':
    case 'recover':
      return <LinkWhileSignedIn />;
  }
}

function Message(props: { readonly text: string; readonly alert?: boolean }) {
  return (
    <div className="shell">
      <main className="main">
        <p role={props.alert === true ? 'alert' : 'status'}>{props.text}</p>
      </main>
    </div>
  );
}

export function App(props: AppProps) {
  // The whole app is drawn again when the language changes (Settings, or the device's).
  useLocale();
  return (
    <ErrorBoundary>
      <Shell {...props} />
    </ErrorBoundary>
  );
}

function Shell(props: AppProps) {
  const route = useRoute();
  const account = props.account;
  const ask = useCallback(() => account.state(), [account]);
  const auth = useAuth(ask, props.channel ?? NO_CHANNEL);
  const status = auth.status;
  const store = props.store;
  const links = props.links ?? NO_LINKS;
  const link = useSyncExternalStore(links.subscribe, links.current);
  const holder = props.accountHolder ?? NO_HOLDER;
  const accountId =
    status.kind === 'signed-in' || status.kind === 'recovery'
      ? (status.state.account?.id ?? null)
      : null;

  // Before any screen of this account asks the server anything.
  useLayoutEffect(() => {
    holder.set(accountId);
  }, [holder, accountId]);

  // Nobody signed in, by whatever path: the latest search and the recent stations leave the
  // phone.
  const signedOut = status.kind === 'signed-out';
  useEffect(() => {
    if (signedOut) {
      store.remove('lastSearch').catch(() => undefined);
      store.remove('recentStations').catch(() => undefined);
    }
  }, [signedOut, store]);

  // Once the server has an admin account, what the single-user app left opens nothing.
  const adminExists =
    status.kind !== 'checking' &&
    status.kind !== 'unreachable' &&
    status.state.signUp !== 'unavailable';
  useEffect(() => {
    if (adminExists) {
      for (const key of LEFTOVERS) {
        store.remove(key).catch(() => undefined);
      }
    }
  }, [adminExists, store]);

  // A link opened while signed in is not for this session.
  const signedIn = status.kind === 'signed-in';
  useEffect(() => {
    if (signedIn && link !== null) {
      links.clear();
    }
  }, [signedIn, link, links]);

  if (status.kind === 'checking') {
    return <Message text={t('app.starting')} />;
  }
  if (auth.codes !== null && status.kind === 'signed-in') {
    return (
      <div className="shell">
        <main className="main">
          <RecoveryCodes codes={auth.codes} onSaved={auth.codesSaved} first />
        </main>
      </div>
    );
  }
  const hint =
    route.name === 'live' ? null : (
      <InstallHint store={store} offer={props.offerInstall ?? browserOffersInstall} />
    );
  if (status.kind === 'signed-out') {
    return (
      <>
        {hint}
        <SignedOutScreens
          route={route}
          auth={auth}
          state={status.state}
          account={props.account}
          store={props.store}
          link={link}
          links={links}
          passkeysSupported={props.passkeysSupported !== false}
        />
      </>
    );
  }
  if (status.kind === 'recovery') {
    return (
      <RecoveryPasskeyScreen
        auth={auth}
        username={status.state.account?.username ?? ''}
        account={watchSession(props.account, {
          signedOut: auth.signedOut,
          accountChanged: () => void auth.refresh(),
        })}
        passkeysSupported={props.passkeysSupported !== false}
      />
    );
  }
  const user = status.kind === 'signed-in' ? status.account : null;
  return (
    <>
      {hint}
      <SignedInApp
        {...props}

        key={user?.id ?? 'unreachable'}
        route={route}
        auth={auth}
        user={user}
        authState={status.kind === 'signed-in' ? status.state : null}
      />
    </>
  );
}

function SignedInApp(
  props: AppProps & {
    readonly route: Route;
    readonly auth: Auth;
    readonly user: AccountView | null;
    readonly authState: AuthState | null;
  },
) {
  const { auth, route } = props;
  const now = props.now ?? nowEpoch;
  const updates = props.updates ?? NO_UPDATES;
  const updateReady = useSyncExternalStore(updates.subscribe, updates.ready);
  const prompt = useStepUpPrompt(props.stepUpWaitMs ?? STEP_UP_WAIT_MS);
  const { signedOut, accept, refresh, changed } = auth;
  const reconnected = useCallback(() => void refresh(), [refresh]);
  const accountChanged = useCallback(() => void changed(), [changed]);
  const { stepUp } = prompt;

  // Every server call reports an ended session or another account; account and admin calls run
  // a step-up when the server asks for one, then try once more (a new passkey: tap again).
  const server = useMemo(() => {
    const events: SessionEvents = { signedOut: () => signedOut(), accountChanged };
    const account = watchSession(props.account, events);
    return {
      engine: watchSession(props.engine, events),
      outcomes: watchSession(props.outcomes, events),
      plainAccount: account,
      account: withStepUp(account, stepUp, ACCOUNT_ACTIONS, new Set(['addPasskey'])),
      admin: withStepUp(watchSession(props.admin, events), stepUp, ADMIN_ACTIONS),
    };
  }, [props.engine, props.outcomes, props.account, props.admin, signedOut, accountChanged, stepUp]);

  // The first-run walkthrough: asked for once per signed-in account (this component is keyed by
  // it), shown when the account has not seen it, never in live mode; Settings opens it again.
  const [introduction, setIntroduction] = useState(false);
  const asked = useRef(false);
  const settingsApi = server.account;
  const signedInUser = props.user !== null;
  useEffect(() => {
    if (!signedInUser || asked.current) {
      return;
    }
    asked.current = true;
    settingsApi.settings().then(
      (settings) => {
        if (!settings.onboarded) {
          setIntroduction(true);
        }
      },
      () => undefined, // nothing shown: it is asked again at the next visit
    );
  }, [signedInUser, settingsApi]);
  const finishIntroduction = useCallback(() => {
    setIntroduction(false);
    // Seen: stored with the account. A failure shows it again at the next visit.
    settingsApi.saveSettings({ onboarded: true }).catch(() => undefined);
  }, [settingsApi]);
  const openIntroduction = useCallback(() => setIntroduction(true), []);

  const state = useAppState({
    engine: server.engine,
    outcomes: server.outcomes,
    account: server.account,
    admin: server.admin,
    store: props.store,
    now,
    user: props.user,
    authState: props.authState,
    signedOut,
    reconnected,
    accountChanged,
  });

  if (state.kind === 'loading') {
    return <Message text={t('app.starting')} />;
  }
  if (state.kind === 'error') {
    return <Message text={state.message} alert />;
  }
  const app = state.value;
  const live = route.name === 'live';
  return (
    <AppProvider value={app}>
      <div className={live ? 'shell shell-live' : 'shell'}>
        {!live && (
          <button
            type="button"
            className="skip-link"
            onClick={() => document.getElementById('main')?.focus()}
          >
            {t('app.skipToContent')}
          </button>
        )}
        {!live && (
          <header className="app-header">
            <h1>{t('app.name')}</h1>
            {props.user !== null && (
              <p className="whoami" data-testid="whoami">
                <Trans
                  k={props.user.role === 'admin' ? 'app.signedInAsAdmin' : 'app.signedInAs'}
                  params={{ username: <strong>{props.user.username}</strong> }}
                />
              </p>
            )}
            <DataAge app={app} now={now()} />
          </header>
        )}
        {!live && updateReady && (
          <div className="update-banner" role="status">
            <p>{t('app.updateReady')}</p>
            <button type="button" className="button primary" onClick={updates.apply}>
              {t('app.updateReload')}
            </button>
          </div>
        )}
        <main id="main" tabIndex={-1} className={live ? 'main main-live' : 'main'}>
          <Screen
            route={route}
            updateReady={updateReady}
            onUpdate={updates.apply}
            onIntroduction={openIntroduction}
          />
          {!live && <AttributionFooter />}
        </main>
        {!live && <BottomNav current={route} />}
        {introduction && !live && prompt.request === null && (
          <Walkthrough onFinish={finishIntroduction} />
        )}
        {prompt.request !== null && (
          <StepUpDialog
            actions={prompt.request.actions}
            confirm={async () => {
              accept(await server.plainAccount.stepUp());
              prompt.done();
            }}
            onCancel={prompt.cancel}
          />
        )}
      </div>
    </AppProvider>
  );
}
