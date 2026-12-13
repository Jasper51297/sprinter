/**
 * Stand-ins for the server in screen tests: an `AppEngine` that answers with the recorded
 * sample search, and an `OutcomeLog` in memory with the server's rules (404 for unknown ids,
 * imports add only new ids). Both record what they were asked.
 */
import type {
  CalibrationSettings,
  CalibrationView,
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
  /** What `/api/calibration` answers; its `settings` follow `setCalibrationSettings`. */
  view: CalibrationView;
  readonly settingsWrites: CalibrationSettings[];
}

/** A server that has learned nothing yet: learning on, no outcomes. */
export const EMPTY_CALIBRATION: CalibrationView = {
  settings: { enabled: true, learnFrom: null },
  inUse: false,
  refused: false,
  updating: false,
  fittedAt: 0,
  outcomes: 0,
  outcomesUsed: 0,
  effectiveOutcomes: 0,
  leftOut: [],
  overall: { profileId: null, factor: 1, outcomes: 0, effectiveOutcomes: 0 },
  profiles: (['relaxed', 'brisk', 'running', 'sprint'] as const).map((profileId) => ({
    profileId,
    factor: 1,
    outcomes: 0,
    effectiveOutcomes: 0,
  })),
  stations: [],
};

const notFound = (): ApiFailure =>
  new ApiFailure(
    'not-found',
    'This outcome is no longer on your Sprinter server.',
    404,
    'not-found',
  );

export function memoryOutcomes(
  initial: readonly StoredOutcome[] = [],
  view: CalibrationView = EMPTY_CALIBRATION,
): MemoryOutcomes {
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
    view,
    settingsWrites: [],
    async calibration() {
      check();
      return log.view;
    },
    async setCalibrationSettings(settings) {
      check();
      log.settingsWrites.push(settings);
      log.view = { ...log.view, settings, updating: true };
      return settings;
    },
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

/**
 * A server that has learned from twelve outcomes: faster than the model at Rotterdam Centraal 6
 * → 14 (with a learned correction), slower at Utrecht Centraal 5 → 18 (no seconds on one pair).
 */
export const LEARNED_CALIBRATION: CalibrationView = {
  ...EMPTY_CALIBRATION,
  inUse: true,
  fittedAt: 1_797_231_000,
  outcomes: 13,
  outcomesUsed: 12,
  effectiveOutcomes: 11.6,
  leftOut: [{ reason: 'platform-unknown', outcomes: 1 }],
  overall: { profileId: null, factor: 0.96, outcomes: 12, effectiveOutcomes: 11.6 },
  profiles: [
    { profileId: 'relaxed', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
    { profileId: 'brisk', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
    { profileId: 'running', factor: 0.92, outcomes: 12, effectiveOutcomes: 11.6 },
    { profileId: 'sprint', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
  ],
  stations: [
    {
      complexId: 'stoparea:17894',
      name: 'Rotterdam Centraal',
      outcomes: 9,
      room: 6,
      just: 2,
      missed: 1,
      timed: 5,
      medianVsModelS: -8.4,
      pairs: [
        {
          fromPlatform: { id: '2993768', code: '6', mode: 'rail' },
          toPlatform: { id: '2993758', code: '14', mode: 'rail' },
          outcomes: 9,
          room: 6,
          just: 2,
          missed: 1,
          timed: 5,
          medianVsModelS: -8.4,
          lastAt: 1_797_230_000,
          corrections: [
            { bucket: 'weekday-peak', correctionS: -6.2, outcomes: 7, effectiveOutcomes: 6.8 },
          ],
        },
      ],
    },
    {
      complexId: 'stoparea:17843',
      name: 'Utrecht Centraal',
      outcomes: 4,
      room: 1,
      just: 1,
      missed: 2,
      timed: 2,
      medianVsModelS: 12,
      pairs: [
        {
          fromPlatform: { id: 'ut-5', code: '5', mode: 'rail' },
          toPlatform: { id: 'ut-18', code: '18', mode: 'rail' },
          outcomes: 3,
          room: 1,
          just: 0,
          missed: 2,
          timed: 2,
          medianVsModelS: 12,
          lastAt: 1_797_229_000,
          corrections: [],
        },
        {
          fromPlatform: { id: 'ut-x', code: null, mode: null },
          toPlatform: { id: 'ut-18', code: '18', mode: 'rail' },
          outcomes: 1,
          room: 0,
          just: 1,
          missed: 0,
          timed: 0,
          medianVsModelS: null,
          lastAt: 1_797_228_000,
          corrections: [],
        },
      ],
    },
  ],
};
