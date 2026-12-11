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

export interface SearchView {
  readonly query: Query;
  readonly result: SearchResult;
  readonly lookup: SearchLookup;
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
  search(query: Query): Promise<SearchView>;
  /** null = no legal path to that platform, or the platform is unknown (never a guess). */
  reestimate(request: ReestimateRequest): Promise<TransferEstimate | null>;
}
