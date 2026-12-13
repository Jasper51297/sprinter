/**
 * The interfaces between the screens and the Sprinter server.
 *
 * The app plans nothing itself: every search, re-estimate and outcome goes to the server's API
 * (`remote-engine.ts`, `remote-outcomes.ts`). The shapes are the generated contracts from
 * `@sprinter/contracts`, so they match what the server sends. Results refer to stations,
 * platforms and trips by row index into the server's timetable snapshot; `SearchView.lookup`
 * names every index a result uses (its keys are those indices as strings).
 *
 * Tests give the screens their own implementations of these interfaces (`src/test/`).
 */
import type {
  CalibrationSettings,
  CalibrationView,
  ImportResult,
  Itinerary,
  OutcomeExport,
  RealtimeLive,
  RealtimePlanned,
  ReestimateRequest,
  Risk,
  SearchRequest,
  SearchView,
  StationOption,
  StatusView,
  StoredOutcome,
  TransferEstimate,
} from '@sprinter/contracts';

/** UTC seconds since 1970-01-01 (CLAUDE.md rule 1). */
export type Epoch = number;
export type Seconds = number;

/** Whether a search used the server's realtime overlay, and why not. */
export type RealtimeStatus = RealtimeLive | RealtimePlanned;
export type PlannedReason = RealtimePlanned['reason'];
export type SlackBand = Itinerary['worstSlackBand'];
export type RiskBand = Risk['band'];

/** Planning on the server. */
export interface AppEngine {
  /** `GET /api/status`: the data the server plans with, its ages and whether it can search. */
  status(): Promise<StatusView>;
  /** `GET /api/station-options`: every station of the server's timetable, sorted by name. */
  stations(): Promise<readonly StationOption[]>;
  /** `POST /api/search`. The server applies its realtime overlay when it has a usable one. */
  search(request: SearchRequest): Promise<SearchView>;
  /**
   * `POST /api/reestimate`: your estimate for a transfer after a live platform change. `null` =
   * no legal path to that platform, or the platform is unknown (never a guess). Carries the
   * search's `snapshotId`; fails with `snapshot-changed` when the server's timetable changed.
   */
  reestimate(request: ReestimateRequest): Promise<TransferEstimate | null>;
}

/** Your outcome log, stored on the server (decision D16). */
export interface OutcomeLog {
  /** Newest first. */
  list(): Promise<StoredOutcome[]>;
  /** Stores the outcome under its record's id. */
  add(outcome: StoredOutcome): Promise<StoredOutcome>;
  /** Sets the seconds to spare (null clears them). Fails with `not-found` for an unknown id. */
  setSpare(id: string, spareS: number | null): Promise<StoredOutcome>;
  /** Fails with `not-found` for an unknown id. */
  remove(id: string): Promise<void>;
  /** The whole log as an export file. */
  exportAll(): Promise<OutcomeExport>;
  /** Sends an export file (JSON text) as it is; the server adds the records whose id is new. */
  importFile(json: string): Promise<ImportResult>;
  /**
   * `GET /api/calibration`: what the server learned from these outcomes (speed factors, per
   * station and platform pair your history and the learned corrections).
   */
  calibration(): Promise<CalibrationView>;
  /**
   * `PUT /api/calibration/settings`: learning on or off, and from when outcomes count. The
   * server learns again in the background; nothing is deleted.
   */
  setCalibrationSettings(settings: CalibrationSettings): Promise<CalibrationSettings>;
}
