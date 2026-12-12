/**
 * Engine contracts: the types and interfaces every stream (data, stations, engine, UI) builds
 * against. Phase 1 defines them; implementations follow in Phase 3.
 *
 * Plain-language summary for reviewers who don't read TypeScript daily:
 * - An `interface` is the shape of an object; `type X = 'a' | 'b'` means "one of these values".
 * - `readonly` means the engine never modifies it.
 * - `number | null` means "a number, or explicitly unknown". The engine never invents a value
 *   where the honest answer is "unknown".
 *
 * Conventions:
 * - Times are `Epoch` (UTC seconds). Local time exists only in the UI, for display.
 * - Inside the engine, stations/platforms/trips are addressed by row index (`*Idx`) into the
 *   snapshot; at the API edge (queries, results) they also carry string ids.
 * - Boundary types (produced by Python) come from `@sprinter/contracts` and keep snake_case.
 */
import type {
  GeometrySource,
  Mode,
  ModeConfig,
  PathFeatures,
  ProfileId,
  RealtimeOverlay,
  SafetyFlag,
  StationArtefact,
} from '@sprinter/contracts';

export type { Mode, ProfileId, RealtimeOverlay, StationArtefact, PathFeatures, SafetyFlag };

/** UTC seconds since 1970-01-01. */
export type Epoch = number;
/** GTFS service date 'YYYYMMDD'. */
export type ServiceDate = string;
/** Seconds (a duration). */
export type Seconds = number;

// ---------------------------------------------------------------------------------------------
// Timetable snapshot (what the engine searches)
// ---------------------------------------------------------------------------------------------

export interface Complex {
  readonly id: string;
  readonly name: string;
  readonly lat: number;
  readonly lon: number;
  readonly iffCode: string | null;
  /** NS's official standard change time (IFF), or null when unknown. */
  readonly standardChangeS: Seconds | null;
}

export interface Platform {
  readonly id: string;
  readonly complexIdx: number;
  /** '5a', '11b'; null for metro stops, which have no platform code in GTFS-NL. */
  readonly code: string | null;
  readonly mode: Mode;
  readonly lat: number;
  readonly lon: number;
}

export interface Route {
  readonly id: string;
  readonly agencyId: string | null;
  readonly shortName: string | null;
  readonly longName: string | null;
  readonly mode: Mode;
}

/** One run of a trip on one service date. */
export interface Trip {
  /** '<gtfs_trip_id>@<YYYYMMDD>' */
  readonly id: string;
  readonly gtfsTripId: string;
  readonly routeIdx: number;
  readonly serviceDate: ServiceDate;
  readonly trainNumber: string | null;
  readonly realtimeTripId: string | null;
  readonly headsign: string | null;
  readonly product: string | null;
  /** This trip's stop events are rows firstEvent .. firstEvent+eventCount-1 of `events`. */
  readonly firstEvent: number;
  readonly eventCount: number;
}

/** Stop events as parallel columns (fast and compact on a phone). Row i = one stop of one trip. */
export interface StopEvents {
  readonly length: number;
  readonly tripIdx: Int32Array;
  readonly seq: Int32Array;
  readonly platformIdx: Int32Array;
  readonly arrival: Uint32Array;
  readonly departure: Uint32Array;
  /** GTFS pickup_type: 0 = can board, 1 = cannot board. */
  readonly pickup: Uint8Array;
  /** GTFS drop_off_type: 0 = can alight, 1 = cannot alight. */
  readonly dropOff: Uint8Array;
}

/** An official change rule from GTFS transfers.txt (NS IFF changes.dat). */
export interface ChangeRule {
  readonly fromPlatformIdx: number;
  readonly toPlatformIdx: number;
  /** null = applies to any trip. */
  readonly fromTripIdx: number | null;
  readonly toTripIdx: number | null;
  /** 0 allowed, 1 timed (onward may wait), 2 minimum time, 3 not possible. */
  readonly transferType: 0 | 1 | 2 | 3;
  readonly minTransferTimeS: Seconds | null;
}

export interface TimetableSnapshot {
  readonly id: string;
  readonly serviceDates: readonly ServiceDate[];
  readonly validFrom: Epoch;
  readonly validTo: Epoch;
  readonly modes: ModeConfig;
  readonly complexes: readonly Complex[];
  readonly platforms: readonly Platform[];
  readonly routes: readonly Route[];
  readonly trips: readonly Trip[];
  readonly events: StopEvents;
  readonly changeRules: readonly ChangeRule[];
}

// ---------------------------------------------------------------------------------------------
// Mobility profile (yours, editable)
// ---------------------------------------------------------------------------------------------

export interface MobilityProfile {
  readonly id: ProfileId;
  readonly label: string;
  /** Horizontal pace on the flat, m/s. */
  readonly flatPaceMps: number;
  /** Stairs: *vertical* metres per second going up / down. */
  readonly stairUpMps: number;
  readonly stairDownMps: number;
  /** How you use escalators; `addedSpeedMps` is your speed on top of the belt. */
  readonly escalator: { readonly mode: 'stand' | 'walk' | 'run'; readonly addedSpeedMps: number };
  /** From the train stopping to you standing on the platform (you wait at the door). */
  readonly alightS: Seconds;
  /** Your own margin, on top of the operator's door-close lead when you respect it. */
  readonly personalReserveS: Seconds;
  /**
   * Plan with the operator's door-close lead (NS: no boarding in the last 20 s, the whistle).
   * Off by default (decision M11): transfers that only work by boarding after the whistle are
   * then offered, with the risk driver `boards-after-whistle`. Official-style results (pass 1)
   * and fallbacks always respect it. A stored profile without this field means false.
   */
  readonly respectDoorCloseLead: boolean;
  /** Lifts are used only when no stairs/escalator path exists; risk then becomes unknown. */
  readonly liftPolicy: 'only-if-no-alternative';
  /** Hide aggressive options below this chance of making it (null = show everything). */
  readonly confidenceFloor: number | null;
}

// ---------------------------------------------------------------------------------------------
// Transfer model: t_needed for one platform pair
// ---------------------------------------------------------------------------------------------

/** Where you are in the train (v1.5, from NS composition data). Unknown in v1. */
export interface VehiclePosition {
  /** Metres from the platform start where your door stops. */
  readonly offsetM: number;
  readonly coach: number | null;
  readonly sector: string | null;
}

export interface TransferContext {
  readonly complexIdx: number;
  readonly fromPlatformIdx: number;
  readonly toPlatformIdx: number;
  readonly profile: MobilityProfile;
  /** Arrival time of the inbound train (for time-of-day corrections). */
  readonly at: Epoch;
  readonly inboundTripIdx: number;
  readonly onwardTripIdx: number;
  readonly inboundPosition?: VehiclePosition;
  readonly onwardPosition?: VehiclePosition;
}

/** Each term of t_needed, in seconds, so the UI can show where the time goes. */
export interface TransferBreakdown {
  readonly alight: Seconds;
  readonly onPlatform: Seconds;
  readonly horizontal: Seconds;
  readonly vertical: Seconds;
  /**
   * Ticket gates: check out and in between rail and metro (decision M7, 10 s); 0 otherwise.
   * Added in Phase 3 (review fixes).
   */
  readonly gates: Seconds;
  /**
   * Operator rule: boarding ends this long before the published departure. 0 when the profile
   * does not respect the door-close lead (decision M11); never reduced when it does.
   */
  readonly doorLead: Seconds;
  readonly reserve: Seconds;
  /**
   * Learned correction (can be negative). It only scales the movement terms (onPlatform,
   * horizontal, vertical) and never makes them negative; alight, gates, door lead and reserve
   * are never reduced.
   */
  readonly calibration: Seconds;
}

export interface TransferEstimate {
  readonly seconds: Seconds;
  /** Uncertainty of `seconds` (1 standard deviation). Large for heuristic geometry. */
  readonly sigmaS: Seconds;
  readonly breakdown: TransferBreakdown;
  /** The path used (the fastest under this profile). */
  readonly path: PathFeatures;
  readonly geometry: GeometrySource;
  /** Human-readable assumptions, e.g. "assumes you are at the best door". Always shown. */
  readonly assumptions: readonly string[];
  readonly safetyFlags: readonly SafetyFlag[];
}

export interface TransferModel {
  readonly kind: 'conservative' | 'aggressive';
  /** null = no legal path exists (never a guess). */
  estimate(ctx: TransferContext): TransferEstimate | null;
}

export interface TransferModels {
  /** Pass 1: NS-style official change times. Also used for fallbacks. */
  readonly conservative: TransferModel;
  /** Pass 2: your personal, platform-pair-specific model. */
  readonly aggressive: TransferModel;
}

// ---------------------------------------------------------------------------------------------
// Risk: how likely you are to make it
// ---------------------------------------------------------------------------------------------

export type RiskBand = 'high' | 'medium' | 'low' | 'unknown';

export type RiskDriverKind =
  | 'inbound-delay'
  | 'model-uncertainty'
  | 'heuristic-geometry'
  | 'no-delay-history'
  | 'platform-not-confirmed'
  | 'platform-change-likely'
  | 'lift-required'
  | 'official-change-not-allowed'
  | 'onward-may-wait'
  | 'realtime-stale'
  /** Allowed by an official (NS-designated) connection, but too short for your profile. */
  | 'official-only'
  /** Only feasible by boarding after the whistle (the door-close lead is off in your profile). */
  | 'boards-after-whistle';

export interface RiskDriver {
  readonly kind: RiskDriverKind;
  readonly detail: string;
}

export interface Risk {
  /** Probability of making it, or null when it cannot be estimated honestly. */
  readonly pMake: number | null;
  readonly band: RiskBand;
  /** What the risk depends on, most important first. Always non-empty for tight transfers. */
  readonly drivers: readonly RiskDriver[];
}

export interface RiskInput {
  /**
   * available − needed. With a realtime overlay, `available` uses realtime times, so a known
   * delay is already inside this slack.
   */
  readonly slackS: Seconds;
  readonly needed: TransferEstimate;
  readonly complexIdx: number;
  readonly inboundTripIdx: number;
  readonly onwardTripIdx: number;
  /** Planned arrival of the inbound train (picks the delay model's time bucket). */
  readonly at: Epoch;
  /**
   * Present in live mode, only when realtime data covers the inbound arrival at this stop.
   * Data older than the freshness limit is not used as "known" (history is used instead) and
   * is flagged `realtime-stale`.
   */
  readonly live?: { readonly inboundDelayS: Seconds; readonly ageS: Seconds };
  /**
   * The platform pair (added in Phase 3, optional). Lets the risk model look up the official
   * change rule and logged outcomes for the pair; without it those drivers are skipped and
   * the pair counts as having no logged outcomes.
   */
  readonly fromPlatformIdx?: number;
  readonly toPlatformIdx?: number;
  /**
   * False when realtime data exists but did not confirm the platforms (e.g. an unknown
   * platform code). Absent = no statement. Added in Phase 3 (review fixes).
   */
  readonly platformConfirmed?: boolean;
}

export interface RiskModel {
  assess(input: RiskInput): Risk;
}

// ---------------------------------------------------------------------------------------------
// Calibration (learned from your logged outcomes; lives only on your phone)
// ---------------------------------------------------------------------------------------------

export interface CalibrationState {
  readonly version: 1;
  /** Multiplier on movement time per profile (1 = model as-is). */
  readonly personal: Readonly<Record<ProfileId, { readonly alpha: number; readonly n: number }>>;
  /** Additive correction per `complexId|fromPlatformId|toPlatformId|timeBucket`. */
  readonly pairs: Readonly<
    Record<string, { readonly betaS: Seconds; readonly sigmaS: Seconds; readonly n: number }>
  >;
}

// ---------------------------------------------------------------------------------------------
// Queries and results
// ---------------------------------------------------------------------------------------------

export interface Query {
  readonly from: string; // complex id
  readonly to: string; // complex id
  readonly departAfter: Epoch;
  /** Range of departures to consider, e.g. 3600 for "the next hour". */
  readonly windowS: Seconds;
  readonly profile: MobilityProfile;
  readonly maxTransfers: number;
}

/** A platform as planned, and as currently assigned (realtime). */
export interface PlatformState {
  readonly plannedIdx: number;
  readonly actualIdx: number | null;
  /** True once realtime has confirmed the platform (or it is the planned one with fresh data). */
  readonly confirmed: boolean;
}

export interface RideLeg {
  readonly kind: 'ride';
  readonly tripIdx: number;
  readonly tripId: string;
  readonly trainNumber: string | null;
  readonly mode: Mode;
  readonly from: PlatformState;
  readonly to: PlatformState;
  readonly departure: Epoch;
  readonly arrival: Epoch;
}

/** 0: slack ≥ 120 s, 1: 60–120 s, 2: 30–60 s, 3: 0–30 s. Lower is more comfortable. */
export type SlackBand = 0 | 1 | 2 | 3;

export interface ItinerarySummary {
  readonly departure: Epoch;
  readonly arrival: Epoch;
  readonly transfers: number;
  readonly trainNumbers: readonly (string | null)[];
}

/** What happens if you miss this transfer. Computed with the conservative model. */
export interface Fallback {
  readonly itinerary: ItinerarySummary | null;
  readonly arrival: Epoch | null;
  /** Extra time versus the aggressive plan if you miss. */
  readonly costVsPlanS: Seconds | null;
  /** Extra time versus simply taking the best baseline option. */
  readonly costVsBaselineS: Seconds | null;
}

export interface TransferLeg {
  readonly kind: 'transfer';
  readonly complexIdx: number;
  readonly inboundTripIdx: number;
  readonly onwardTripIdx: number;
  readonly from: PlatformState;
  readonly to: PlatformState;
  readonly availableS: Seconds;
  readonly needed: TransferEstimate;
  /** What NS-style rules require; null if the official rules forbid this change. */
  readonly conservativeNeededS: Seconds | null;
  readonly slackS: Seconds;
  /** Flat pace you'd need if everything else goes as modelled (null if not meaningful). */
  readonly requiredPaceMps: number | null;
  /** True when official rules would not offer this transfer. */
  readonly tight: boolean;
  readonly risk: Risk;
  /** Present for tight transfers. */
  readonly fallback: Fallback | null;
  /**
   * Your personal estimate with the profile as set (the door-close lead counted only when you
   * respect it); null when your model has no path. Live mode judges with this. Added in Phase 3
   * (review round 2, optional).
   */
  readonly personalNeeded?: TransferEstimate | null;
}

export type Leg = RideLeg | TransferLeg;

/** The bet: what you gain if you make it, what it costs if you don't. */
export interface Bet {
  readonly pMake: number | null;
  readonly savingIfMadeS: Seconds;
  readonly costIfMissedVsBaselineS: Seconds | null;
  /** p·saving − (1−p)·cost; null when pMake is unknown. */
  readonly expectedSavingS: Seconds | null;
  /** Missing it costs nothing versus the baseline. */
  readonly freeBet: boolean;
}

export interface Itinerary {
  readonly kind: 'baseline' | 'aggressive';
  readonly legs: readonly Leg[];
  readonly departure: Epoch;
  readonly arrival: Epoch;
  readonly transfers: number;
  readonly worstSlackBand: SlackBand;
  /** Time saved versus the best baseline option departing no earlier; null for baselines. */
  readonly savingS: Seconds | null;
  readonly bet: Bet | null;
  /** Shown on every aggressive option: this is Sprinter's estimate, not NS information. */
  readonly label: 'baseline' | 'sprinter-estimate';
}

export interface SearchDiagnostics {
  readonly runs: number;
  readonly rounds: number;
  readonly labels: number;
  /** Trips the searches tried to board: a deterministic measure of work (optional: additive). */
  readonly boardings?: number;
}

export interface SearchResult {
  readonly baseline: readonly Itinerary[];
  /** Only the options the official planner would not show (the diff). */
  readonly aggressive: readonly Itinerary[];
  readonly diagnostics: SearchDiagnostics;
}

/** A transfer the verification harness expects to find (resolved golden case). */
export interface ExpectedTransfer {
  readonly complexId: string;
  readonly arriveTripId: string;
  readonly departTripId: string;
}

/** Why an expected transfer was or wasn't found. Each variant names what to fix. */
export type TransferDiagnosis =
  | { readonly kind: 'found'; readonly itinerary: Itinerary }
  | { readonly kind: 'trip-not-in-snapshot'; readonly tripId: string }
  | { readonly kind: 'outside-window'; readonly detail: string }
  | { readonly kind: 'max-transfers'; readonly needed: number }
  | { readonly kind: 'no-path'; readonly detail: string }
  | {
      readonly kind: 'infeasible';
      readonly availableS: Seconds;
      readonly needed: TransferEstimate;
    }
  | { readonly kind: 'dominated-by'; readonly itinerary: Itinerary }
  /**
   * A journey through the transfer exists, but its bet is not shown (decision M12): this
   * official itinerary, leaving no earlier, arrives as early.
   */
  | { readonly kind: 'saves-no-time'; readonly itinerary: Itinerary }
  /**
   * The pass-2 journey that matches or beats the best journey through the transfer is a bet that
   * is not shown: its chance of making all its transfers (`pMake`) is below the profile's
   * confidence floor. `itinerary` is that bet; it need not use the transfer itself.
   */
  | {
      readonly kind: 'below-confidence-floor';
      readonly itinerary: Itinerary;
      readonly pMake: number;
      readonly floor: number;
    }
  | { readonly kind: 'not-implemented' };

export interface Engine {
  /** Baseline and aggressive itineraries for a query. Pure: same inputs, same output. */
  search(query: Query, overlay?: RealtimeOverlay): SearchResult;
  /** Best conservative continuation if you miss a connection at `from`. */
  fallbackFrom(
    from: { readonly complexId: string; readonly platformId: string; readonly time: Epoch },
    to: string,
    excludeTripIds: readonly string[],
    overlay?: RealtimeOverlay,
  ): Itinerary | null;
  /** Explains whether and why an expected transfer appears in the results. */
  explainTransfer(
    query: Query,
    expected: ExpectedTransfer,
    overlay?: RealtimeOverlay,
  ): TransferDiagnosis;
}

export type EngineFactory = (
  snapshot: TimetableSnapshot,
  transferModels: TransferModels,
  risk: RiskModel,
  calibration?: CalibrationState,
) => Engine;
