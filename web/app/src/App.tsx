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
 * "I saved them". Once the server says it has an admin account, a device token left on the
 * phone by the single-user app is deleted.
 */
import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react';
import type { AccountView, AuthState } from '@sprinter/contracts';
import { useAuth, useStepUpPrompt, type Auth } from './auth.tsx';
import { AttributionFooter } from './components/AttributionFooter.tsx';
import { BottomNav } from './components/BottomNav.tsx';
import { DataAge } from './components/DataAge.tsx';
import { RecoveryCodes } from './components/RecoveryCodes.tsx';
import { StepUpDialog } from './components/StepUpDialog.tsx';
import type { AccountApi, AdminApi, AppEngine, Epoch, OutcomeLog } from './engine/api.ts';
import { watchSignedOut, withStepUp } from './engine/session.ts';
import { nowEpoch } from './domain/time.ts';
import { useRoute, type Route } from './routes.ts';
import { AccountScreen } from './screens/AccountScreen.tsx';
import { AdminScreen } from './screens/AdminScreen.tsx';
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
}

function Screen(props: { route: Route; updateReady: boolean; onUpdate: () => void }) {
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
      return <SettingsScreen updateReady={props.updateReady} onUpdate={props.onUpdate} />;
    case 'account':
      return <AccountScreen />;
    case 'admin':
      return <AdminScreen />;
    case 'privacy':
      return <PrivacyScreen />;
    case 'signup':
    case 'recover':
      return <LinkWhileSignedIn route={r} />;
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
  const route = useRoute();
  const account = props.account;
  const ask = useCallback(() => account.state(), [account]);
  const auth = useAuth(ask);
  const status = auth.status;
  const store = props.store;

  // Once the server has an admin account, a device token left on the phone opens nothing.
  const adminExists =
    status.kind !== 'checking' &&
    status.kind !== 'unreachable' &&
    status.state.signUp !== 'unavailable';
  useEffect(() => {
    if (adminExists) {
      store.remove('deviceToken').catch(() => undefined);
    }
  }, [adminExists, store]);

  if (status.kind === 'checking') {
    return <Message text="Starting Sprinter…" />;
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
  if (status.kind === 'signed-out') {
    return (
      <SignedOutScreens
        route={route}
        auth={auth}
        state={status.state}
        account={props.account}
        store={props.store}
        passkeysSupported={props.passkeysSupported !== false}
      />
    );
  }
  if (status.kind === 'recovery') {
    return (
      <RecoveryPasskeyScreen
        auth={auth}
        account={watchSignedOut(props.account, auth.signedOut)}
        passkeysSupported={props.passkeysSupported !== false}
      />
    );
  }
  return (
    <SignedInApp
      {...props}
      route={route}
      auth={auth}
      user={status.kind === 'signed-in' ? status.account : null}
      authState={status.kind === 'signed-in' ? status.state : null}
    />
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
  const prompt = useStepUpPrompt();
  const { signedOut, accept, refresh } = auth;
  const reconnected = useCallback(() => void refresh(), [refresh]);
  const { stepUp } = prompt;

  // Every server call reports an ended session; account and admin calls run a step-up when the
  // server asks for one, then try once more.
  const server = useMemo(() => {
    const account = watchSignedOut(props.account, signedOut);
    return {
      engine: watchSignedOut(props.engine, signedOut),
      outcomes: watchSignedOut(props.outcomes, signedOut),
      plainAccount: account,
      account: withStepUp(account, stepUp),
      admin: withStepUp(watchSignedOut(props.admin, signedOut), stepUp),
    };
  }, [props.engine, props.outcomes, props.account, props.admin, signedOut, stepUp]);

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
  });

  if (state.kind === 'loading') {
    return <Message text="Starting Sprinter…" />;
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
          <header className="app-header">
            <h1>Sprinter</h1>
            <DataAge app={app} now={now()} />
            {updateReady && (
              <button type="button" className="button subtle update" onClick={updates.apply}>
                New version ready: reload
              </button>
            )}
          </header>
        )}
        <main id="main" className={live ? 'main main-live' : 'main'}>
          <Screen route={route} updateReady={updateReady} onUpdate={updates.apply} />
          {!live && <AttributionFooter />}
        </main>
        {!live && <BottomNav current={route} />}
        {prompt.request !== null && (
          <StepUpDialog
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
