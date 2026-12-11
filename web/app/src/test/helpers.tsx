/** UI test helpers: the FakeEngine in-process, a fresh IndexedDB, the App at a given route. */
import { render, type RenderResult } from '@testing-library/react';
import type { Epoch } from '@sprinter/engine';
import { App } from '../App.tsx';
import type { AppEngine } from '../engine/api.ts';
import { createFakeEngine } from '../engine/fake-engine.ts';
import type { Store } from '../storage/db.ts';
import { freshStore, T0 } from './fixtures.ts';

export { freshStore, T0 };

export interface Rendered extends RenderResult {
  readonly engine: AppEngine;
  readonly store: Store;
}

export async function renderApp(
  options: { now?: () => Epoch; store?: Store; engine?: AppEngine; hash?: string } = {},
): Promise<Rendered> {
  const store = options.store ?? (await freshStore());
  const engine = options.engine ?? createFakeEngine(T0);
  window.location.hash = options.hash ?? '';
  const result = render(<App engine={engine} store={store} now={options.now ?? (() => T0)} />);
  return { ...result, engine, store };
}
