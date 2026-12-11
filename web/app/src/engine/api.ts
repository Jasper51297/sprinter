/**
 * The small interface between the UI and whatever engine runs in the Web Worker.
 *
 * The UI never touches the timetable snapshot directly: it asks this interface for stations
 * and search results. Results are the frozen engine contract types (`SearchResult`,
 * `Itinerary`, ...) plus a `SearchLookup` that names the stations, platforms and trips the
 * itineraries refer to by index. Two implementations exist:
 *
 * - `FakeEngine` (fake-engine.ts): demo itineraries built with the engine's test DSL. Used until
 *   the real engine lands.
 * - `createRealAppEngine` (real-engine.ts): wraps the real `Engine` from `@sprinter/engine`.
 *
 * Everything crossing this interface must survive structured cloning (the worker boundary):
 * plain objects, arrays, numbers, strings. No functions, no class instances.
 */
import type {
  Epoch,
  MobilityProfile,
  Mode,
  Query,
  SearchResult,
  Seconds,
  TransferEstimate,
} from '@sprinter/engine';

export interface StationOption {
  readonly id: string;
  readonly name: string;
  /** NS/IFF station code ('ut'), when known. */
  readonly code: string | null;
}

export interface ComplexInfo {
  readonly id: string;
  readonly name: string;
  readonly iffCode: string | null;
}

export interface PlatformInfo {
  readonly id: string;
  readonly code: string | null;
  readonly mode: Mode;
  readonly complexIdx: number;
}

export interface TripInfo {
  readonly id: string;
  readonly trainNumber: string | null;
  readonly product: string | null;
  readonly headsign: string | null;
  readonly mode: Mode;
  readonly serviceDate: string;
}

/** Names for every index an itinerary refers to. Keys are snapshot row indices. */
export interface SearchLookup {
  readonly complexes: Readonly<Record<number, ComplexInfo>>;
  readonly platforms: Readonly<Record<number, PlatformInfo>>;
  readonly trips: Readonly<Record<number, TripInfo>>;
}

/**
 * Why a search used planned times only.
 *
 * - `not-requested`: the caller gave no clock, or the results were saved by an older version.
 * - `demo`: the FakeEngine has no live data at all.
 * - `no-token`: no device token on this phone, so nothing was asked.
 * - `offline`: the server could not be reached.
 * - `timeout`: the server did not answer within the overlay timeout.
 * - `refused`: the server refused the device token (401, or 429 after failed attempts).
 * - `unavailable`: the server has no overlay (503), another HTTP error, or the data was invalid.
 * - `mismatch`: the overlay belongs to a different timetable snapshot than the one loaded.
 * - `stale`: the overlay's `as_of` is more than 10 minutes old.
 */
export type PlannedReason =
  | 'not-requested'
  | 'demo'
  | 'no-token'
  | 'offline'
  | 'timeout'
  | 'refused'
  | 'unavailable'
  | 'mismatch'
  | 'stale';

/** Whether a search used the realtime overlay (delays, cancellations, platform changes). */
export type RealtimeStatus =
  | {
      readonly kind: 'live';
      /** The overlay's `as_of` (UTC epoch seconds, server clock). */
      readonly asOf: Epoch;
      /** The overlay's age when the search ran (never negative). */
      readonly ageS: Seconds;
      /**
       * Set when the overlay could not be refreshed for this search and an older one (still
       * within the 10-minute limit) was used instead.
       */
      readonly notRefreshed: PlannedReason | null;
    }
  | { readonly kind: 'planned'; readonly reason: PlannedReason };

export interface SearchView {
  readonly query: Query;
  readonly result: SearchResult;
  readonly lookup: SearchLookup;
  /** Whether delays were applied to this result. */
  readonly realtime: RealtimeStatus;
}

export interface SearchOptions {
  /**
   * The current time (UTC epoch seconds), from the UI's clock. Needed to judge how old the
   * realtime overlay is; without it the search uses planned times only.
   */
  readonly now?: Epoch;
}

export type DataSourceKind = 'demo' | 'network' | 'cache' | 'missing';

export interface DatasetStatus {
  readonly source: DataSourceKind;
  /** When the dataset was built (UTC epoch seconds); null when unknown or missing. */
  readonly builtAt: Epoch | null;
}

export interface DataStatus {
  /** True while the FakeEngine is answering: nothing shown is a real timetable. */
  readonly demo: boolean;
  readonly snapshotId: string;
  readonly timetable: DatasetStatus & {
    readonly validFrom: Epoch | null;
    readonly validTo: Epoch | null;
    /** Service days covered ('YYYYMMDD', Amsterdam). Empty for demo data: no limit. */
    readonly serviceDates: readonly string[];
  };
  readonly stations: DatasetStatus;
  readonly delays: DatasetStatus;
  /** Operator door-close lead per mode (from the snapshot's ModeConfig). Not a profile value. */
  readonly doorCloseLeadS: Readonly<Partial<Record<Mode, Seconds>>>;
  readonly attribution: readonly string[];
}

/** Ask the engine for a fresh estimate after a live platform change. */
export interface ReestimateRequest {
  readonly complexIdx: number;
  readonly fromPlatformIdx: number;
  /** The newly assigned platform code of the onward train ('7a'). */
  readonly toPlatformCode: string;
  readonly inboundTripIdx: number;
  readonly onwardTripIdx: number;
  readonly at: Epoch;
  readonly profile: MobilityProfile;
}

export interface AppEngine {
  status(): Promise<DataStatus>;
  stations(): Promise<readonly StationOption[]>;
  /**
   * Plan a journey. With `options.now`, the real engine first makes sure it holds a realtime
   * overlay at most 60 s old (fetching one if needed) and applies it; any problem with the
   * overlay means planned times, never a failed search.
   */
  search(query: Query, options?: SearchOptions): Promise<SearchView>;
  /** null = no legal path to that platform, or the platform is unknown (never a guess). */
  reestimate(request: ReestimateRequest): Promise<TransferEstimate | null>;
}
