/** UI test helpers: the App with a fixture server (signed in unless the test says otherwise),
 * a fresh IndexedDB, at a given route. */
import { render, screen, type RenderResult } from '@testing-library/react';
import type { UserEvent } from '@testing-library/user-event';
import type { SearchView } from '@sprinter/contracts';
import { App } from '../App.tsx';
import type { AppEngine, Epoch, OutcomeLog } from '../engine/api.ts';
import type { Store } from '../storage/db.ts';
import { freshStore, SAMPLE, SAMPLE_NOW, TOKEN } from './fixtures.ts';
import {
  fixtureEngine,
  memoryAccounts,
  memoryOutcomes,
  type AccountsFake,
  type FixtureEngine,
  type MemoryOutcomes,
} from './server.ts';

export { freshStore, SAMPLE, SAMPLE_NOW, TOKEN };

export interface Rendered<
  E extends AppEngine = FixtureEngine,
  O extends OutcomeLog = MemoryOutcomes,
> extends RenderResult {
  readonly engine: E;
  readonly outcomes: O;
  readonly accounts: AccountsFake;
  readonly store: Store;
}

/** The id of the account `memoryAccounts()` signs in. */
export const ACCOUNT_ID = 'acct0001abcdefghijklmnop';

/** Save a search as the app keeps it (`lastSearch`), received at `at`, for `accountId`. */
export async function saveSearch(
  store: Store,
  view: SearchView = SAMPLE,
  at: Epoch = SAMPLE_NOW,
  accountId: string = ACCOUNT_ID,
) {
  await store.set('lastSearch', { view, receivedAt: at, accountId });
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
  } = {},
): Promise<Rendered<E, O>> {
  const store = options.store ?? (await freshStore());
  const engine = options.engine ?? (fixtureEngine() as unknown as E);
  const outcomes = options.outcomes ?? (memoryOutcomes() as unknown as O);
  const accounts = options.accounts ?? memoryAccounts();
  window.location.hash = options.hash ?? '';
  const result = render(
    <App
      engine={engine}
      outcomes={outcomes}
      account={accounts.account}
      admin={accounts.admin}
      store={store}
      now={options.now ?? (() => SAMPLE_NOW)}
      passkeysSupported={options.passkeysSupported ?? true}
    />,
  );
  return { ...result, engine, outcomes, accounts, store };
}

/** Schiedam Centrum → Utrecht Centraal, leave now: the question the sample search answers. */
export async function searchSample(user: UserEvent): Promise<void> {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(await screen.findByRole('button', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('ut');
  await user.click(await screen.findByRole('button', { name: /Utrecht Centraal/ }));
  await user.click(screen.getByRole('button', { name: 'Search' }));
  await screen.findByRole('heading', { name: 'Sprinter bets' });
}
