/** Start the engine worker and expose it to the UI as a plain AppEngine. */
import { wrap } from 'comlink';
import type { AppEngine } from './api.ts';

export function startEngineWorker(): AppEngine {
  const worker = new Worker(new URL('./worker.ts', import.meta.url), {
    type: 'module',
    name: 'sprinter-engine',
  });
  const remote = wrap<AppEngine>(worker);
  return {
    status: () => remote.status(),
    stations: () => remote.stations(),
    search: (query, options) => remote.search(query, options),
    reestimate: (request) => remote.reestimate(request),
  };
}
