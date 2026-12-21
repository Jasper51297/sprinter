/** UI test helpers: the App with a fixture server (signed in unless the test says otherwise),
 * a fresh IndexedDB, at a given route. */
import { render, screen, type RenderResult } from '@testing-library/react';
import type { UserEvent } from '@testing-library/user-event';
import type { SearchView } from '@sprinter/contracts';
import {
  accountHolder as newAccountHolder,
  App,
  type AccountHolder,
  type UpdateSignal,
} from '../App.tsx';
import type { AuthChannel } from '../auth.tsx';
import { captureLinks, type LinkCapture } from '../link.ts';
import type { AppEngine, Epoch, OutcomeLog } from '../engine/api.ts';
import type { Store } from '../storage/db.ts';
import { BEST_BET, freshStore, SAMPLE, SAMPLE_NOW, TOKEN } from './fixtures.ts';
import {
  fixtureEngine,
  memoryAccounts,
  memoryOutcomes,
  type AccountsFake,
  type FixtureEngine,
  type MemoryOutcomes,
} from './server.ts';

export { BEST_BET, freshStore, SAMPLE, SAMPLE_NOW, TOKEN };

export interface Rendered<
  E extends AppEngine = FixtureEngine,
  O extends OutcomeLog = MemoryOutcomes,
> extends RenderResult {
  readonly engine: E;
  readonly outcomes: O;
  readonly accounts: AccountsFake;
  readonly store: Store;
  readonly links: LinkCapture;
  readonly accountHolder: AccountHolder;
}

let lastLinks: LinkCapture | null = null;

/** Tabs that hear each other (a stand-in for the browser's BroadcastChannel). */
export function sharedChannel(): AuthChannel & { readonly announced: number } {
  const listeners = new Set<() => void>();
  const channel = {
    announced: 0,
    announce() {
      channel.announced += 1;
      listeners.forEach((l) => l());
    },
    listen(onChange: () => void) {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
  };
  return channel;
}

/** The id of the account `memoryAccounts()` signs in. */
export const ACCOUNT_ID = 'acct0001abcdefghijklmnop';

/** Save a search as the app keeps it (`lastSearch`: its pages), received at `at`, for
 * `accountId`. */
export async function saveSearch(
  store: Store,
  view: SearchView = SAMPLE,
  at: Epoch = SAMPLE_NOW,
  accountId: string = ACCOUNT_ID,
) {
  await store.set('lastSearch', { pages: [{ view, receivedAt: at }], accountId });
}

export async function renderApp<
  E extends AppEngine = FixtureEngine,
  O extends OutcomeLog = MemoryOutcomes,
>(
  options: {
    now?: () => Epoch;
    store?: Store;
    engine?: E;
    outcomes?: O;
    /** Accounts on the stand-in server; default: signed in as a user. */
    accounts?: AccountsFake;
    hash?: string;
    passkeysSupported?: boolean;
    channel?: AuthChannel;
    stepUpWaitMs?: number;
    updates?: UpdateSignal;
    /** Whether the iPhone install hint applies (default: no). */
    offerInstall?: boolean;
  } = {},
): Promise<Rendered<E, O>> {
  const store = options.store ?? (await freshStore());
  const engine = options.engine ?? (fixtureEngine() as unknown as E);
  const outcomes = options.outcomes ?? (memoryOutcomes() as unknown as O);
  const accounts = options.accounts ?? memoryAccounts();
  window.location.hash = options.hash ?? '';
  // As main.tsx does first of all: a link token leaves the address before anything renders.
  lastLinks?.dispose();
  const links = captureLinks(window);
  lastLinks = links;
  const accountHolder: AccountHolder = newAccountHolder();
  const result = render(
    <App
      engine={engine}
      outcomes={outcomes}
      account={accounts.account}
      admin={accounts.admin}
      store={store}
      now={options.now ?? (() => SAMPLE_NOW)}
      passkeysSupported={options.passkeysSupported ?? true}
      links={links}
      accountHolder={accountHolder}
      {...(options.channel === undefined ? {} : { channel: options.channel })}
      {...(options.stepUpWaitMs === undefined ? {} : { stepUpWaitMs: options.stepUpWaitMs })}
      {...(options.updates === undefined ? {} : { updates: options.updates })}
      offerInstall={() => options.offerInstall === true}
    />,
  );
  return { ...result, engine, outcomes, accounts, store, links, accountHolder };
}

/** Schiedam Centrum → Utrecht Centraal, leave now: the question the sample search answers. */
export async function searchSample(user: UserEvent): Promise<void> {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('ut');
  await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
  await user.click(screen.getByRole('button', { name: 'Search' }));
  await screen.findByRole('heading', { name: 'Sprinter bets' });
}
