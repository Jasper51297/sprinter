/**
 * Stand-ins for the server in screen tests: an `AppEngine` that answers with the recorded
 * sample search, and an `OutcomeLog` in memory with the server's rules (404 for unknown ids,
 * imports add only new ids). Both record what they were asked.
 */
import type {
  OutcomeExport,
  ReestimateRequest,
  SearchRequest,
  SearchView,
  StationOption,
  StatusView,
  StoredOutcome,
  TransferEstimate,
} from '@sprinter/contracts';
import type { AppEngine, OutcomeLog } from '../engine/api.ts';
import { ApiFailure } from '../engine/http.ts';
import { SAMPLE, SAMPLE_STATUS, STATIONS } from './fixtures.ts';

export interface FixtureEngine extends AppEngine {
  readonly searches: SearchRequest[];
  readonly reestimates: ReestimateRequest[];
  statusCalls: number;
  /** Set to make the next calls fail. */
  failure: ApiFailure | null;
}

export interface FixtureOptions {
  readonly status?: StatusView;
  readonly stations?: readonly StationOption[];
  /** The answer to the n-th search (0-based); default: the sample, with the request's query. */
  readonly view?: (request: SearchRequest, n: number) => SearchView;
  readonly reestimate?: (request: ReestimateRequest) => Promise<TransferEstimate | null>;
}

/** The sample's answer to `request`: its results, with the query that was asked. */
export function sampleFor(request: SearchRequest, base: SearchView = SAMPLE): SearchView {
  return {
    ...base,
    query: {
      ...base.query,
      from: request.from,
      to: request.to,
      departAfter: request.departAfter,
      windowS: request.windowS ?? base.query.windowS,
      maxTransfers: request.maxTransfers ?? base.query.maxTransfers,
      profile: request.profile,
    },
  };
}

export function fixtureEngine(options: FixtureOptions = {}): FixtureEngine {
  const engine: FixtureEngine = {
    searches: [],
    reestimates: [],
    statusCalls: 0,
    failure: null,
    async status() {
      engine.statusCalls += 1;
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.status ?? SAMPLE_STATUS;
    },
    async stations() {
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.stations ?? STATIONS;
    },
    async search(request) {
      engine.searches.push(request);
      if (engine.failure !== null) {
        throw engine.failure;
      }
      const view = options.view ?? ((r: SearchRequest) => sampleFor(r));
      return view(request, engine.searches.length - 1);
    },
    async reestimate(request) {
      engine.reestimates.push(request);
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.reestimate === undefined ? null : options.reestimate(request);
    },
  };
  return engine;
}

export interface MemoryOutcomes extends OutcomeLog {
  readonly items: Map<string, StoredOutcome>;
  readonly imports: string[];
  /** Set to make the next calls fail. */
  failure: ApiFailure | null;
}

const notFound = (): ApiFailure =>
  new ApiFailure(
    'not-found',
    'This outcome is no longer on your Sprinter server.',
    404,
    'not-found',
  );

export function memoryOutcomes(initial: readonly StoredOutcome[] = []): MemoryOutcomes {
  const items = new Map(initial.map((o) => [o.record.id, o] as const));
  const check = (): void => {
    if (log.failure !== null) {
      throw log.failure;
    }
  };
  const log: MemoryOutcomes = {
    items,
    imports: [],
    failure: null,
    async list() {
      check();
      return [...items.values()].sort((a, b) => b.record.at - a.record.at);
    },
    async add(outcome) {
      check();
      items.set(outcome.record.id, outcome);
      return outcome;
    },
    async setSpare(id, spareS) {
      check();
      const found = items.get(id);
      if (found === undefined) {
        throw notFound();
      }
      const updated = { ...found, record: { ...found.record, spare_s: spareS } };
      items.set(id, updated);
      return updated;
    },
    async remove(id) {
      check();
      if (!items.delete(id)) {
        throw notFound();
      }
    },
    async exportAll(): Promise<OutcomeExport> {
      check();
      return {
        format_version: 1,
        exported_at: 0,
        app_version: 'sprinter-server test',
        records: [...items.values()].map((o) => o.record),
      };
    },
    async importFile(json) {
      check();
      log.imports.push(json);
      const file = JSON.parse(json) as OutcomeExport;
      let added = 0;
      for (const record of file.records) {
        if (!items.has(record.id)) {
          items.set(record.id, { record, display: null });
          added += 1;
        }
      }
      return { added, skipped: file.records.length - added };
    },
  };
  return log;
}
