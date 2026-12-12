/** UI test helpers: the App with a fixture server, a fresh IndexedDB, at a given route. */
import { render, screen, type RenderResult } from '@testing-library/react';
import type { UserEvent } from '@testing-library/user-event';
import type { SearchView } from '@sprinter/contracts';
import { App } from '../App.tsx';
import type { AppEngine, Epoch, OutcomeLog } from '../engine/api.ts';
import type { Store } from '../storage/db.ts';
import { freshStore, SAMPLE, SAMPLE_NOW, TOKEN } from './fixtures.ts';
import {
  fixtureEngine,
  memoryOutcomes,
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
  readonly store: Store;
}

/** Save a search as the app keeps it (`lastSearch`), received at `at`. */
export async function saveSearch(store: Store, view: SearchView = SAMPLE, at: Epoch = SAMPLE_NOW) {
  await store.set('lastSearch', { view, receivedAt: at });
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
    hash?: string;
    /** The device token saved before the app starts; null for none. Default: a token. */
    token?: string | null;
  } = {},
): Promise<Rendered<E, O>> {
  const store = options.store ?? (await freshStore());
  const token = options.token === undefined ? TOKEN : options.token;
  if (token !== null && (await store.get('deviceToken')) === undefined) {
    await store.set('deviceToken', token);
  }
  const engine = options.engine ?? (fixtureEngine() as unknown as E);
  const outcomes = options.outcomes ?? (memoryOutcomes() as unknown as O);
  window.location.hash = options.hash ?? '';
  const result = render(
    <App
      engine={engine}
      outcomes={outcomes}
      store={store}
      now={options.now ?? (() => SAMPLE_NOW)}
    />,
  );
  return { ...result, engine, outcomes, store };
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
