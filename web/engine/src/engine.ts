/**
 * The Sprinter engine: two McRAPTOR passes and their diff (decisions D7–D9, M3).
 *
 * - Pass 1 (baseline): the conservative, NS-style model. What an official planner would show.
 * - Pass 2 (personal): a transfer is feasible when your personal model OR the official rules
 *   allow it, so pass 2 is never worse than pass 1. The worst slack band is a criterion.
 * - Aggressive options: pass-2 journeys in the window with at least one transfer that the
 *   official rules would not offer (available < conservative time, or forbidden), and that no
 *   baseline journey beats (leaves no earlier, arrives no later, no more transfers).
 * - Every tight transfer gets a fallback computed with the conservative model (D9), and every
 *   aggressive option a bet: saving if made, cost if missed, expected saving (risk-model.md).
 * See docs/engine.md for a prose walk-through.
 */
import type { Mode, RealtimeOverlay } from '@sprinter/contracts';
import type {
  Bet,
  Engine,
  EngineFactory,
  Epoch,
  ExpectedTransfer,
  Fallback,
  Itinerary,
  ItinerarySummary,
  Leg,
  MobilityProfile,
  PlatformState,
  Query,
  RideLeg,
  Risk,
  RiskDriver,
  RiskInput,
  RiskModel,
  SearchDiagnostics,
  SearchResult,
  SlackBand,
  TimetableSnapshot,
  TransferContext,
  TransferDiagnosis,
  TransferEstimate,
  TransferLeg,
  TransferModels,
} from './contracts.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { dominates, journeyOf, pareto, type Journey, type Ride } from './search/journey.ts';
import {
  McRaptor,
  slackBand,
  type Label,
  type NeededFn,
  type SearchStats,
} from './search/raptor.ts';
import { buildTimetable, type Timetable } from './search/timetable.ts';
import { formatLocalTime } from './time/amsterdam.ts';
import {
  doorLeadS,
  neededSecondsOf,
  officialChangeBoundS,
  validateProfile,
  type PersonalTransferModel,
} from './transfer/index.ts';

/** False only for the stub. The verification harness reads this. */
export const ENGINE_IMPLEMENTED = true;

/** Ride limit for the diagnosis searches (enough to say how many transfers a journey needs). */
const DIAGNOSIS_MAX_TRIPS = 8;
/** Ride limit for `fallbackFrom` when no query says otherwise (4 transfers). */
const DEFAULT_MAX_TRIPS = 5;
/**
 * Journey horizon: a search never boards a train that leaves more than this after the end of
 * the query's window (for a fallback: after the missed connection's arrival). It keeps a
 * search's cost independent of how many days the snapshot holds (docs/engine.md).
 */
export const JOURNEY_HORIZON_S = 24 * 3600;

type MutableContext = { -readonly [K in keyof TransferContext]: TransferContext[K] };
type Pass = 'baseline' | 'aggressive';

export interface Plan {
  readonly tt: Timetable;
  readonly query: Query;
  readonly from: number;
  readonly to: number;
  readonly departures: readonly number[];
  readonly result: SearchResult;
  readonly pass1: readonly Journey[];
  readonly pass2: readonly Journey[];
  readonly build: Builder;
}

interface Builder {
  itinerary(j: Journey, pass: Pass): Itinerary;
  /** The pass-1 journey leaving no earlier than `dep` that arrives first (the bet's reference). */
  reference(dep: number): Journey | null;
}

function product(values: readonly number[]): number {
  return values.reduce((a, b) => a * b, 1);
}

export class SprinterEngine implements Engine {
  private base: Timetable | null = null;
  private readonly overlays = new WeakMap<RealtimeOverlay, Timetable>();
  private readonly tripIndex = new Map<string, number>();
  private readonly complexIndex = new Map<string, number>();
  private readonly platformIndex = new Map<string, number>();
  private readonly conservativeSeconds;
  private readonly personalSeconds;
  // Plain fields, not constructor parameter properties: Node runs this file by stripping types.
  private readonly snapshot: TimetableSnapshot;
  private readonly models: TransferModels;
  private readonly risk: RiskModel;
  /** Upper bound on official change times (see officialChangeBoundS). */
  private readonly ruleHorizonS: number;

  /**
   * Calibration is not an argument here: it reaches the engine only through the transfer models
   * (and the risk model), so there is one source for it.
   */
  constructor(snapshot: TimetableSnapshot, models: TransferModels, risk: RiskModel) {
    this.snapshot = snapshot;
    this.models = models;
    this.risk = risk;
    snapshot.trips.forEach((t, i) => this.tripIndex.set(t.id, i));
    snapshot.complexes.forEach((c, i) => this.complexIndex.set(c.id, i));
    snapshot.platforms.forEach((p, i) => this.platformIndex.set(p.id, i));
    this.conservativeSeconds = neededSecondsOf(models.conservative);
    this.ruleHorizonS = officialChangeBoundS(snapshot, models.conservative);
    this.personalSeconds = neededSecondsOf(models.aggressive);
  }

  // -------------------------------------------------------------------------------------------
  // Public API
  // -------------------------------------------------------------------------------------------

  search(query: Query, overlay?: RealtimeOverlay): SearchResult {
    return this.plan(query, overlay).result;
  }

  fallbackFrom(
    from: { readonly complexId: string; readonly platformId: string; readonly time: Epoch },
    to: string,
    excludeTripIds: readonly string[],
    overlay?: RealtimeOverlay,
  ): Itinerary | null {
    const tt = this.timetable(overlay);
    const complex = this.complexIndex.get(from.complexId);
    const platform = this.platformIndex.get(from.platformId);
    const target = this.complexIndex.get(to);
    if (
      complex === undefined ||
      platform === undefined ||
      target === undefined ||
      tt.platformComplex[platform] !== complex
    ) {
      return null;
    }
    const exclude = new Set<number>();
    for (const id of excludeTripIds) {
      const t = this.tripIndex.get(id);
      if (t !== undefined) {
        exclude.add(t);
      }
    }
    const profile = DEFAULT_PROFILES.relaxed;
    const stats: SearchStats = { runs: 0, rounds: 0, labels: 0, boardings: 0 };
    const best = this.continuation(
      tt,
      platform,
      from.time,
      -1,
      exclude,
      target,
      DEFAULT_MAX_TRIPS,
      profile,
      stats,
    );
    if (best === null) {
      return null;
    }
    const query: Query = {
      from: from.complexId,
      to,
      departAfter: from.time,
      windowS: 0,
      profile,
      maxTransfers: DEFAULT_MAX_TRIPS - 1,
    };
    return this.builder(tt, query, target, [], stats).itinerary(best, 'baseline');
  }

  explainTransfer(
    query: Query,
    expected: ExpectedTransfer,
    overlay?: RealtimeOverlay,
  ): TransferDiagnosis {
    const inTrip = this.tripIndex.get(expected.arriveTripId);
    if (inTrip === undefined) {
      return { kind: 'trip-not-in-snapshot', tripId: expected.arriveTripId };
    }
    const outTrip = this.tripIndex.get(expected.departTripId);
    if (outTrip === undefined) {
      return { kind: 'trip-not-in-snapshot', tripId: expected.departTripId };
    }
    for (const id of [expected.complexId, query.from, query.to]) {
      if (!this.complexIndex.has(id)) {
        return { kind: 'no-path', detail: `station ${id} is not in the snapshot` };
      }
    }
    const cx = this.complexIndex.get(expected.complexId) as number;
    const plan = this.plan(query, overlay);
    const found = [...plan.result.aggressive, ...plan.result.baseline].find((it) =>
      it.legs.some(
        (l) =>
          l.kind === 'transfer' &&
          l.complexIdx === cx &&
          l.inboundTripIdx === inTrip &&
          l.onwardTripIdx === outTrip,
      ),
    );
    if (found !== undefined) {
      return { kind: 'found', itinerary: found };
    }
    return this.whyNot(plan, cx, inTrip, outTrip);
  }

  // -------------------------------------------------------------------------------------------
  // Planning
  // -------------------------------------------------------------------------------------------

  private readonly whistleCopies = new WeakMap<MobilityProfile, MobilityProfile>();

  /** The profile with the door-close lead respected (one copy per profile, so caches stay warm). */
  private withWhistle(profile: MobilityProfile): MobilityProfile {
    if (profile.respectDoorCloseLead === true) {
      return profile;
    }
    let copy = this.whistleCopies.get(profile);
    if (copy === undefined) {
      copy = { ...profile, respectDoorCloseLead: true };
      this.whistleCopies.set(profile, copy);
    }
    return copy;
  }

  /** Search options that depend on the engine's inputs, not on the query. */
  private searchExtras(): { ruleHorizonS: number } {
    return { ruleHorizonS: this.ruleHorizonS };
  }

  private timetable(overlay?: RealtimeOverlay): Timetable {
    if (overlay === undefined) {
      this.base ??= buildTimetable(this.snapshot, this.tripIndex);
      return this.base;
    }
    let tt = this.overlays.get(overlay);
    if (tt === undefined) {
      tt = buildTimetable(this.snapshot, this.tripIndex, overlay);
      this.overlays.set(overlay, tt);
    }
    return tt;
  }

  private complexOf(id: string): number {
    const idx = this.complexIndex.get(id);
    if (idx === undefined) {
      throw new RangeError(`unknown station complex '${id}'`);
    }
    return idx;
  }

  /** NeededFn for one pass: conservative (pass 1 and fallbacks) or personal-or-official (pass 2). */
  private neededFn(
    kind: 'conservative' | 'combined',
    profile: MobilityProfile,
    tt: Timetable,
  ): NeededFn {
    const ctx: MutableContext = {
      complexIdx: 0,
      fromPlatformIdx: 0,
      toPlatformIdx: 0,
      profile,
      at: 0,
      inboundTripIdx: -1,
      onwardTripIdx: -1,
    };
    const conservative = this.conservativeSeconds;
    const personal = this.personalSeconds;
    return (from, to, inTrip, outTrip, at) => {
      ctx.complexIdx = tt.platformComplex[from] as number;
      ctx.fromPlatformIdx = from;
      ctx.toPlatformIdx = to;
      ctx.at = at;
      ctx.inboundTripIdx = inTrip;
      ctx.onwardTripIdx = outTrip;
      const c = conservative(ctx);
      if (kind === 'conservative') {
        return c;
      }
      const p = personal(ctx);
      return p === null ? c : c === null ? p : Math.min(p, c);
    };
  }

  /** Distinct departure times from the origin within the window, latest first. */
  private originDepartures(
    tt: Timetable,
    from: number,
    departAfter: Epoch,
    windowS: number,
  ): number[] {
    const times = new Set<number>();
    for (
      let i = tt.complexPlatStart[from] as number;
      i < (tt.complexPlatStart[from + 1] as number);
      i++
    ) {
      const q = tt.complexPlats[i] as number;
      for (let j = tt.platPatStart[q] as number; j < (tt.platPatStart[q + 1] as number); j++) {
        const pat = tt.platPatPattern[j] as number;
        if ((tt.patStart[pat] as number) > departAfter + windowS) {
          break; // a platform's patterns are in order of their first departure
        }
        const pos = tt.platPatPos[j] as number;
        const depAt = (t: number) =>
          tt.departure[(tt.tripFirst[tt.patTrips[t] as number] as number) + pos] as number;
        // Departures at one stop only grow along a pattern: start at the first in the window.
        let t = tt.patTripStart[pat] as number;
        let hi = tt.patTripStart[pat + 1] as number;
        while (t < hi) {
          const mid = (t + hi) >> 1;
          if (depAt(mid) < departAfter) {
            t = mid + 1;
          } else {
            hi = mid;
          }
        }
        for (; t < (tt.patTripStart[pat + 1] as number) && depAt(t) <= departAfter + windowS; t++) {
          if (tt.pickup[(tt.tripFirst[tt.patTrips[t] as number] as number) + pos] === 0) {
            times.add(depAt(t));
          }
        }
      }
    }
    const sorted = [...times].sort((a, b) => b - a);
    return sorted.length > 0 ? sorted : [departAfter];
  }

  /**
   * One McRAPTOR range search from `from`; returns the destination labels found. The runs for
   * the window board origin trains only inside it, so a journey leaving after the window never
   * hides one leaving inside it. With `afterWindow`, one more, separate run from just after the
   * window finds the best journeys leaving later (references for "time saved", never shown).
   */
  private range(
    tt: Timetable,
    from: number,
    departures: readonly number[],
    options: {
      needed: NeededFn;
      useBand: boolean;
      maxTrips: number;
      to?: number;
      targetEvent?: number;
      windowEnd: number;
      afterWindow?: boolean;
      keepTrips?: ReadonlySet<number>;
    },
    stats: SearchStats,
  ): Label[] {
    const start = tt.complexPlatStart[from] as number;
    if (start === tt.complexPlatStart[from + 1]) {
      return [];
    }
    // One seed is enough: boarding from the origin needs no transfer, at any of its platforms.
    const seedPlatform = tt.complexPlats[start] as number;
    const searchOptions = {
      tt,
      needed: options.needed,
      useBand: options.useBand,
      maxTrips: options.maxTrips,
      targetComplex: options.to ?? -1,
      ...(options.targetEvent === undefined ? {} : { targetEvent: options.targetEvent }),
      skipComplexes: [from],
      ...(options.keepTrips === undefined ? {} : { keepTrips: options.keepTrips }),
      boardUntil: options.windowEnd + JOURNEY_HORIZON_S,
      ...this.searchExtras(),
    };
    const seed = (time: number) => [
      { platform: seedPlatform, time, inboundTrip: -1, viaTransfer: false },
    ];
    const raptor = new McRaptor({ ...searchOptions, lastOriginDeparture: options.windowEnd });
    const labels: Label[] = [];
    for (const time of departures) {
      labels.push(...raptor.runFrom(seed(time)));
    }
    addStats(stats, raptor.stats);
    if (options.afterWindow === true) {
      const after = new McRaptor(searchOptions);
      labels.push(...after.runFrom(seed(options.windowEnd + 1)));
      addStats(stats, after.stats);
    }
    return labels;
  }

  /**
   * Both passes, with their raw Pareto journeys. Not part of the Engine contract: `search`
   * returns `plan(...).result`; tests use the raw passes to check pass-level invariants.
   */
  plan(query: Query, overlay?: RealtimeOverlay): Plan {
    validateProfile(query.profile);
    const tt = this.timetable(overlay);
    const from = this.complexOf(query.from);
    const to = this.complexOf(query.to);
    const stats: SearchStats = { runs: 0, rounds: 0, labels: 0, boardings: 0 };
    const maxTrips = Math.max(1, query.maxTransfers + 1);
    const windowEnd = query.departAfter + query.windowS;
    const departures =
      from === to ? [] : this.originDepartures(tt, from, query.departAfter, query.windowS);
    const search = (kind: 'conservative' | 'combined') =>
      this.range(
        tt,
        from,
        departures,
        {
          needed: this.neededFn(kind, query.profile, tt),
          useBand: kind === 'combined',
          maxTrips,
          to,
          windowEnd,
          afterWindow: true,
        },
        stats,
      ).map((l) => journeyOf(l, tt));
    const pass1 = pareto(search('conservative'), false, windowEnd);
    const pass2 = pareto(search('combined'), true, windowEnd);
    const inWindow = (j: Journey) => j.dep >= query.departAfter && j.dep <= windowEnd;
    const build = this.builder(tt, query, to, pass1, stats);

    const baseline = pass1
      .filter(inWindow)
      .map((j) => build.itinerary(j, 'baseline'))
      .sort(
        (a, b) => a.departure - b.departure || a.arrival - b.arrival || a.transfers - b.transfers,
      );
    const aggressive = rank(
      pass2
        .filter(
          (j) =>
            inWindow(j) &&
            this.hasTightTransfer(tt, j, query.profile) &&
            !pass1.some((b) => dominates(b, j, false, windowEnd)),
        )
        // Decision M12: a bet that saves no time against an official option is not shown (and
        // its fallbacks are not searched).
        .filter((j) => savesTime(build, j))
        .map((j) => build.itinerary(j, 'aggressive')),
      query.profile.confidenceFloor,
    );
    const diagnostics: SearchDiagnostics = { ...stats };
    return {
      tt,
      query,
      from,
      to,
      departures,
      result: { baseline, aggressive, diagnostics },
      pass1,
      pass2,
      build,
    };
  }

  private context(
    tt: Timetable,
    inRide: Ride,
    outRide: Ride,
    profile: MobilityProfile,
  ): TransferContext {
    const from = tt.platformIdx[inRide.alightEvent] as number;
    return {
      complexIdx: tt.platformComplex[from] as number,
      fromPlatformIdx: from,
      toPlatformIdx: tt.platformIdx[outRide.boardEvent] as number,
      profile,
      at: tt.arrival[inRide.alightEvent] as number,
      inboundTripIdx: inRide.trip,
      onwardTripIdx: outRide.trip,
    };
  }

  /** True when some transfer of the journey is one the official rules would not offer. */
  private hasTightTransfer(tt: Timetable, j: Journey, profile: MobilityProfile): boolean {
    for (let i = 1; i < j.rides.length; i++) {
      const inRide = j.rides[i - 1] as Ride;
      const outRide = j.rides[i] as Ride;
      const official = this.conservativeSeconds(this.context(tt, inRide, outRide, profile));
      const available =
        (tt.departure[outRide.boardEvent] as number) - (tt.arrival[inRide.alightEvent] as number);
      if (official === null || available < official) {
        return true;
      }
    }
    return false;
  }

  /** Best conservative continuation after arriving at `platform` at `time` (D9). */
  private continuation(
    tt: Timetable,
    platform: number,
    time: Epoch,
    inboundTrip: number,
    exclude: ReadonlySet<number>,
    target: number,
    maxTrips: number,
    profile: MobilityProfile,
    stats: SearchStats,
  ): Journey | null {
    const raptor = new McRaptor({
      tt,
      needed: this.neededFn('conservative', profile, tt),
      useBand: false,
      maxTrips,
      targetComplex: target,
      skipComplexes: [tt.platformComplex[platform] as number],
      excludeTrips: exclude,
      boardUntil: time + JOURNEY_HORIZON_S,
      ...this.searchExtras(),
    });
    const labels = raptor.runFrom([{ platform, time, inboundTrip, viaTransfer: true }]);
    addStats(stats, raptor.stats);
    let best: Label | null = null;
    for (const l of labels) {
      if (best === null || l.arr < best.arr || (l.arr === best.arr && l.round < best.round)) {
        best = l;
      }
    }
    return best === null ? null : journeyOf(best, tt);
  }

  // -------------------------------------------------------------------------------------------
  // Building itineraries
  // -------------------------------------------------------------------------------------------

  private builder(
    tt: Timetable,
    query: Query,
    target: number,
    pass1: readonly Journey[],
    stats: SearchStats,
  ): Builder {
    const fallbacks = new Map<string, Journey | null>();
    const liveAgeS = tt.overlay === null ? 0 : Math.max(0, query.departAfter - tt.overlay.as_of);
    const maxTrips = Math.max(1, query.maxTransfers + 1);

    /** Earliest baseline arrival among baselines leaving no earlier than `dep`. */
    const referenceJourney = (dep: number): Journey | null => {
      let best: Journey | null = null;
      for (const b of pass1) {
        if (b.dep >= dep && (best === null || b.arr < best.arr)) {
          best = b;
        }
      }
      return best;
    };
    const baselineRef = (dep: number): number | null => referenceJourney(dep)?.arr ?? null;

    const platformState = (ev: number): PlatformState => {
      const confirmed = tt.tripRealtime[this.snapshot.events.tripIdx[ev] as number] === 1;
      return {
        plannedIdx: this.snapshot.events.platformIdx[ev] as number,
        actualIdx:
          confirmed && tt.platformUnresolved[ev] === 0 ? (tt.platformIdx[ev] as number) : null,
        confirmed: confirmed && tt.platformUnresolved[ev] === 0,
      };
    };

    const rideLeg = (r: Ride): RideLeg => {
      const trip = this.snapshot.trips[r.trip] as TimetableSnapshot['trips'][number];
      return {
        kind: 'ride',
        tripIdx: r.trip,
        tripId: trip.id,
        trainNumber: trip.trainNumber,
        mode: tt.tripMode[r.trip] as RideLeg['mode'],
        from: platformState(r.boardEvent),
        to: platformState(r.alightEvent),
        departure: tt.departure[r.boardEvent] as number,
        arrival: tt.arrival[r.alightEvent] as number,
      };
    };

    const summary = (j: Journey): ItinerarySummary => ({
      departure: j.dep,
      arrival: j.arr,
      transfers: j.transfers,
      trainNumbers: j.rides.map(
        (r) => (this.snapshot.trips[r.trip] as { trainNumber: string | null }).trainNumber,
      ),
    });

    const fallbackFor = (
      inRide: Ride,
      outRide: Ride,
      planArrival: number,
      reference: number | null,
    ): Fallback => {
      const key = `${inRide.alightEvent}|${outRide.trip}`;
      let j = fallbacks.get(key);
      if (j === undefined) {
        j = this.continuation(
          tt,
          tt.platformIdx[inRide.alightEvent] as number,
          tt.arrival[inRide.alightEvent] as number,
          inRide.trip,
          new Set([inRide.trip, outRide.trip]),
          target,
          maxTrips,
          query.profile,
          stats,
        );
        fallbacks.set(key, j);
      }
      return {
        itinerary: j === null ? null : summary(j),
        arrival: j === null ? null : j.arr,
        costVsPlanS: j === null ? null : j.arr - planArrival,
        costVsBaselineS: j === null || reference === null ? null : j.arr - reference,
      };
    };

    // Pass 1 (baseline) and fallbacks always keep the door-close lead (CLAUDE.md rule 7): their
    // personal annotations (official-only, risk, pace) use the profile with the whistle on, so
    // they read the same whatever the profile's switch says.
    const whistleOn = this.withWhistle(query.profile);

    const transferLeg = (
      inRide: Ride,
      outRide: Ride,
      pass: Pass,
      planArrival: number,
      reference: number | null,
    ): TransferLeg => {
      const ctx = this.context(tt, inRide, outRide, query.profile);
      const available = (tt.departure[outRide.boardEvent] as number) - ctx.at;
      // Your estimate with the profile as set (shown in live mode and on bets).
      const personal = this.models.aggressive.estimate(ctx);
      const judgeCtx = pass === 'baseline' ? { ...ctx, profile: whistleOn } : ctx;
      const judged = pass === 'baseline' ? this.models.aggressive.estimate(judgeCtx) : personal;
      const conservative = this.models.conservative.estimate(ctx);
      const tight = conservative === null || available < conservative.seconds;
      // Allowed by an official rule, but your personal model says it does not fit.
      const officialOnly = judged === null || judged.seconds > available;
      const needed = chooseNeeded(
        pass === 'baseline' ? [conservative] : [personal, conservative],
        available,
      );
      const slackS = available - needed.seconds;
      const from = platformState(inRide.alightEvent);
      const to = platformState(outRide.boardEvent);
      // Live only when realtime covers this arrival; the risk model checks its age.
      const live =
        tt.arrivalKnown[inRide.alightEvent] === 1
          ? {
              live: {
                inboundDelayS:
                  ctx.at - (this.snapshot.events.arrival[inRide.alightEvent] as number),
                ageS: liveAgeS,
              },
            }
          : {};
      const riskInput: RiskInput = {
        slackS,
        needed,
        complexIdx: ctx.complexIdx,
        inboundTripIdx: inRide.trip,
        onwardTripIdx: outRide.trip,
        at: this.snapshot.events.arrival[inRide.alightEvent] as number,
        fromPlatformIdx: ctx.fromPlatformIdx,
        toPlatformIdx: ctx.toPlatformIdx,
        ...live,
        ...(tt.overlay === null ? {} : { platformConfirmed: from.confirmed && to.confirmed }),
      };
      const assessed = this.risk.assess(riskInput);
      // Decision M11: with the door-close lead off in the profile, say so when this change only
      // works by boarding after the whistle. Only for changes your estimate made possible (tight
      // ones): a change that meets NS's time is boarded before the whistle by definition.
      // pMake is kept (it stays ranked by EV).
      const whistleS = doorLeadS(this.snapshot.modes, tt.tripMode[outRide.trip] as Mode);
      const afterWhistle: RiskDriver[] =
        pass === 'aggressive' &&
        tight &&
        query.profile.respectDoorCloseLead !== true &&
        slackS < whistleS
          ? [
              {
                kind: 'boards-after-whistle',
                detail: `boarding ${Math.ceil(whistleS - slackS)} s into the last ${whistleS} s before departure: the operator does not allow it and the doors may already be closing`,
              },
            ]
          : [];
      const withDriver: Risk = { ...assessed, drivers: [...afterWhistle, ...assessed.drivers] };
      const risk: Risk = officialOnly
        ? {
            pMake: null,
            band: 'unknown',
            drivers: [
              { kind: 'official-only', detail: officialOnlyText(conservative, judged, available) },
              ...withDriver.drivers,
            ],
          }
        : withDriver;
      return {
        kind: 'transfer',
        complexIdx: ctx.complexIdx,
        inboundTripIdx: inRide.trip,
        onwardTripIdx: outRide.trip,
        from,
        to,
        availableS: available,
        needed,
        conservativeNeededS: conservative === null ? null : conservative.seconds,
        slackS,
        requiredPaceMps: this.requiredPace(judgeCtx, judged, available),
        tight,
        risk,
        // Every transfer the bet depends on gets its fallback: the tight ones, and those only
        // an official rule allows.
        fallback:
          pass === 'aggressive' && (tight || officialOnly)
            ? fallbackFor(inRide, outRide, planArrival, reference)
            : null,
        personalNeeded: personal,
      };
    };

    return {
      reference: referenceJourney,
      itinerary: (j: Journey, pass: Pass): Itinerary => {
        const reference = pass === 'aggressive' ? baselineRef(j.dep) : null;
        const legs: Leg[] = [];
        j.rides.forEach((r, i) => {
          if (i > 0) {
            legs.push(transferLeg(j.rides[i - 1] as Ride, r, pass, j.arr, reference));
          }
          legs.push(rideLeg(r));
        });
        const transfers = legs.filter((l): l is TransferLeg => l.kind === 'transfer');
        const worstSlackBand = transfers.reduce<SlackBand>(
          (worst, l) => Math.max(worst, slackBand(l.slackS)) as SlackBand,
          0,
        );
        return {
          kind: pass,
          legs,
          departure: j.dep,
          arrival: j.arr,
          transfers: j.transfers,
          worstSlackBand,
          savingS: pass === 'aggressive' && reference !== null ? reference - j.arr : null,
          bet: pass === 'aggressive' ? betOf(j.arr, transfers, reference) : null,
          label: pass === 'aggressive' ? 'sprinter-estimate' : 'baseline',
        };
      },
    };
  }

  /** Flat pace that would use up exactly the available time, all else as modelled. */
  private requiredPace(
    ctx: TransferContext,
    personal: TransferEstimate | null,
    available: number,
  ): number | null {
    const model = this.models.aggressive as Partial<PersonalTransferModel>;
    if (model.requiredPaceMps !== undefined) {
      return model.requiredPaceMps.call(this.models.aggressive, ctx, available);
    }
    // Any other model: from its breakdown, reading `calibration` as a plain additive term.
    if (personal === null) {
      return null;
    }
    const b = personal.breakdown;
    const flatM = (b.onPlatform + b.horizontal) * ctx.profile.flatPaceMps;
    const budget =
      available - b.alight - b.gates - b.doorLead - b.reserve - b.calibration - b.vertical;
    return flatM > 0 && budget > 0 ? flatM / budget : null;
  }

  // -------------------------------------------------------------------------------------------
  // Diagnosis
  // -------------------------------------------------------------------------------------------

  private whyNot(plan: Plan, cx: number, inTrip: number, outTrip: number): TransferDiagnosis {
    const { tt, query } = plan;
    const name = (t: number) => {
      const trip = this.snapshot.trips[t] as { trainNumber: string | null; id: string };
      return trip.trainNumber === null ? `trip ${trip.id}` : `train ${trip.trainNumber}`;
    };
    const station = (this.snapshot.complexes[cx] as { name: string }).name;
    for (const t of [inTrip, outTrip]) {
      if (tt.tripCancelled[t] === 1) {
        return { kind: 'no-path', detail: `${name(t)} is cancelled (realtime)` };
      }
    }
    const inTripRow = this.snapshot.trips[inTrip] as { firstEvent: number; eventCount: number };
    const outTripRow = this.snapshot.trips[outTrip] as { firstEvent: number; eventCount: number };
    let alight = -1;
    for (
      let ev = inTripRow.firstEvent + 1;
      ev < inTripRow.firstEvent + inTripRow.eventCount;
      ev++
    ) {
      if (tt.platformComplex[tt.platformIdx[ev] as number] === cx) {
        alight = ev;
      }
    }
    let board = -1;
    for (
      let ev = outTripRow.firstEvent + outTripRow.eventCount - 2;
      ev >= outTripRow.firstEvent;
      ev--
    ) {
      if (tt.platformComplex[tt.platformIdx[ev] as number] === cx) {
        board = ev;
      }
    }
    if (alight === -1 || board === -1) {
      const missing = alight === -1 ? inTrip : outTrip;
      return { kind: 'no-path', detail: `${name(missing)} does not call at ${station} (there)` };
    }
    if (tt.dropOff[alight] !== 0) {
      return {
        kind: 'no-path',
        detail: `${name(inTrip)} does not let passengers off at ${station}`,
      };
    }
    if (tt.pickup[board] !== 0) {
      return { kind: 'no-path', detail: `${name(outTrip)} does not take passengers at ${station}` };
    }
    const inRide: Ride = { trip: inTrip, boardEvent: -1, alightEvent: alight };
    const outRide: Ride = { trip: outTrip, boardEvent: board, alightEvent: -1 };
    const ctx = this.context(tt, inRide, outRide, query.profile);
    const available = (tt.departure[board] as number) - ctx.at;
    const personal = this.models.aggressive.estimate(ctx);
    const conservative = this.models.conservative.estimate(ctx);
    if (personal === null && conservative === null) {
      return {
        kind: 'no-path',
        detail: `no legal walking path between these platforms at ${station}`,
      };
    }
    const feasible = [personal, conservative].some((e) => e !== null && e.seconds <= available);
    if (!feasible) {
      return {
        kind: 'infeasible',
        availableS: available,
        needed: (personal ?? conservative) as TransferEstimate,
      };
    }

    // Can the inbound train be reached from the origin in the window, and the destination
    // from the onward train? Searched with the same pass-2 model, with a generous ride limit.
    const stats: SearchStats = { runs: 0, rounds: 0, labels: 0, boardings: 0 };
    const needed = this.neededFn('combined', query.profile, tt);
    const windowEnd = query.departAfter + query.windowS;
    const prefixes = this.range(
      tt,
      plan.from,
      plan.departures,
      {
        needed,
        useBand: true,
        maxTrips: DIAGNOSIS_MAX_TRIPS,
        targetEvent: alight,
        windowEnd,
        // Waiting for the expected train is allowed even if an earlier one of its line fits.
        keepTrips: new Set([inTrip]),
      },
      stats,
    ).filter((l) => l.dep >= query.departAfter && l.dep <= windowEnd);
    const window = `${formatLocalTime(query.departAfter)}–${formatLocalTime(windowEnd)}`;
    if (prefixes.length === 0) {
      return {
        kind: 'outside-window',
        detail: `${name(inTrip)} (arrives ${station} ${formatLocalTime(ctx.at)}) cannot be reached leaving between ${window}`,
      };
    }
    const suffixSearch = new McRaptor({
      tt,
      needed,
      useBand: true,
      maxTrips: DIAGNOSIS_MAX_TRIPS,
      targetComplex: plan.to,
      skipComplexes: [cx],
      firstRoundTrips: new Set([outTrip]),
      // The same horizon as the query's own search, so the diagnosis explains that search.
      boardUntil: windowEnd + JOURNEY_HORIZON_S,
      ...this.searchExtras(),
    });
    const suffixes = suffixSearch.runFrom([
      { platform: ctx.fromPlatformIdx, time: ctx.at, inboundTrip: inTrip, viaTransfer: true },
    ]);
    if (suffixes.length === 0) {
      return {
        kind: 'outside-window',
        detail: `the destination cannot be reached after ${name(outTrip)} within ${DIAGNOSIS_MAX_TRIPS - 1} transfers`,
      };
    }
    const k1 = Math.min(...prefixes.map((l) => l.round));
    const k2 = Math.min(...suffixes.map((l) => l.round));
    if (k1 + k2 - 1 > query.maxTransfers) {
      return { kind: 'max-transfers', needed: k1 + k2 - 1 };
    }
    // A journey through the transfer within the limits: the latest departure with the fewest
    // rides before it, and the earliest arrival the remaining ride budget allows after it.
    const prefix = prefixes.filter((l) => l.round === k1).reduce((a, b) => (b.dep > a.dep ? b : a));
    const budget = query.maxTransfers + 1 - k1;
    const suffix = suffixes
      .filter((l) => l.round <= budget)
      .reduce((a, b) => (b.arr < a.arr || (b.arr === a.arr && b.round < a.round) ? b : a));
    const through: Journey = {
      rides: [],
      dep: prefix.dep,
      arr: suffix.arr,
      transfers: k1 + suffix.round - 1,
      band: Math.max(prefix.band, suffix.band),
    };
    const asJourney = (it: Itinerary): Journey => ({
      rides: [],
      dep: it.departure,
      arr: it.arrival,
      transfers: it.transfers,
      band: 0,
    });
    const shown = [...plan.result.aggressive, ...plan.result.baseline].find((it) =>
      dominates(asJourney(it), through, false),
    );
    if (shown !== undefined) {
      return { kind: 'dominated-by', itinerary: shown };
    }
    const raw =
      plan.pass2.find((j) => dominates(j, through, true, windowEnd)) ??
      plan.pass2.find((j) => dominates(j, through, false, windowEnd));
    if (raw !== undefined) {
      const pass: Pass = this.hasTightTransfer(tt, raw, query.profile) ? 'aggressive' : 'baseline';
      const reference = plan.build.reference(raw.dep);
      if (pass === 'aggressive' && reference !== null && !savesTime(plan.build, raw)) {
        // Decision M12: the bet through this transfer is not shown because this official
        // itinerary, leaving no earlier, arrives as early.
        return { kind: 'saves-no-time', itinerary: plan.build.itinerary(reference, 'baseline') };
      }
      const itinerary = plan.build.itinerary(raw, pass);
      const floor = query.profile.confidenceFloor;
      const pMake = chanceOf(itinerary);
      if (pass === 'aggressive' && floor !== null && pMake !== null && pMake < floor) {
        // The bet is not shown because its chance is below the profile's confidence floor.
        return { kind: 'below-confidence-floor', itinerary, pMake, floor };
      }
      return { kind: 'dominated-by', itinerary };
    }
    /* v8 ignore next 4 -- pass 2 always holds a journey at least as good (McRAPTOR is complete) */
    return {
      kind: 'outside-window',
      detail: `a journey through this transfer exists (leaving ${formatLocalTime(through.dep)}) but was not returned`,
    };
  }
}

/** Decision M12: an aggressive journey is shown only when it arrives before its reference. */
function savesTime(build: Builder, j: Journey): boolean {
  const reference = build.reference(j.dep);
  return reference === null || reference.arr - j.arr > 0;
}

/**
 * Why a change only the official rules allow is shown with unknown risk: an NS-designated
 * connection, or NS's change time, allows it, but your profile needs more time.
 */
function officialOnlyText(
  official: TransferEstimate | null,
  personal: TransferEstimate | null,
  available: number,
): string {
  const why = official?.assumptions[0] ?? '';
  const basis =
    why.includes('designated') || why.includes('timed connection')
      ? 'allowed by an NS-designated connection'
      : `meets NS's change time (${Math.round(official?.seconds ?? 0)} s)`;
  return personal === null
    ? `${basis}; your model has no walking path`
    : `${basis}, but your profile needs ${Math.round(personal.seconds)} s for the ${available} s available`;
}

function addStats(into: SearchStats, from: SearchStats): void {
  into.runs += from.runs;
  into.rounds += from.rounds;
  into.labels += from.labels;
  into.boardings += from.boardings;
}

/** The estimate that makes the transfer feasible with the least time; never undefined for a found transfer. */
function chooseNeeded(
  candidates: readonly (TransferEstimate | null)[],
  available: number,
): TransferEstimate {
  let best: TransferEstimate | null = null;
  for (const e of candidates) {
    if (e !== null && e.seconds <= available && (best === null || e.seconds < best.seconds)) {
      best = e;
    }
  }
  if (best === null) {
    throw new Error('internal: a transfer the search accepted has no feasible estimate');
  }
  return best;
}

/**
 * Transfers the bet depends on: the tight ones, and those only an official rule allows while
 * your model says they do not fit (their risk is unknown, so the bet becomes unknown too).
 */
function inBet(l: TransferLeg): boolean {
  return l.tight || l.risk.drivers.some((d) => d.kind === 'official-only');
}

/** The bet of docs/risk-model.md for an aggressive itinerary (exported for tests). */
export function betOf(
  arrival: number,
  legs: readonly TransferLeg[],
  reference: number | null,
): Bet | null {
  if (reference === null) {
    return null;
  }
  const tight = legs.filter(inBet);
  const ps = tight.map((l) => l.risk.pMake);
  const fs = tight.map((l) => l.fallback?.arrival ?? null);
  const pMake = ps.every((p): p is number => p !== null) ? product(ps) : null;
  const fallbacks = fs.every((f): f is number => f !== null) ? fs : null;
  let expectedSavingS: number | null = null;
  if (pMake !== null && fallbacks !== null) {
    // E[arrival] − reference, summed as differences (epochs are ~1.8e9: subtracting two
    // large sums would lose sub-second precision).
    let reach = 1;
    let expectedLateness = 0;
    tight.forEach((l, i) => {
      const p = l.risk.pMake as number;
      expectedLateness += reach * (1 - p) * ((fallbacks[i] as number) - reference);
      reach *= p;
    });
    expectedLateness += reach * (arrival - reference);
    expectedSavingS = -expectedLateness;
  }
  return {
    pMake,
    savingIfMadeS: reference - arrival,
    costIfMissedVsBaselineS:
      fallbacks === null ? null : Math.max(...fallbacks.map((f) => f - reference)),
    expectedSavingS,
    freeBet: fallbacks !== null && fallbacks.every((f) => f <= reference),
  };
}

/** Chance of making every tight transfer, or null when any of them is unknown. */
function chanceOf(it: Itinerary): number | null {
  const ps = it.legs.flatMap((l) => (l.kind === 'transfer' && inBet(l) ? [l.risk.pMake] : []));
  return ps.every((p): p is number => p !== null) ? product(ps) : null;
}

/**
 * Decision M3: rank by expected time saved; options with unknown risk after the known ones
 * (those by saving if made). A profile's confidence floor hides known options below it.
 * Exported for tests.
 */
export function rank(items: readonly Itinerary[], floor: number | null): Itinerary[] {
  const key = (it: Itinerary) => it.bet?.expectedSavingS ?? null;
  const byNullableDesc = (a: number | null, b: number | null) =>
    a === null ? (b === null ? 0 : 1) : b === null ? -1 : b - a;
  return items
    .filter((it) => {
      const p = chanceOf(it);
      return floor === null || p === null || p >= floor;
    })
    .sort((a, b) => {
      const ka = chanceOf(a) === null ? 1 : 0;
      const kb = chanceOf(b) === null ? 1 : 0;
      return (
        ka - kb ||
        (ka === 0 ? byNullableDesc(key(a), key(b)) : 0) ||
        byNullableDesc(a.savingS, b.savingS) ||
        a.arrival - b.arrival ||
        b.departure - a.departure
      );
    });
}

/**
 * The engine factory. Its `calibration` argument (part of the frozen EngineFactory contract) is
 * ignored: pass calibration to `createTransferModels` and `createRiskModel` instead, the only
 * place it is read.
 */
export const createEngine: EngineFactory = (snapshot, transferModels, risk) =>
  new SprinterEngine(snapshot, transferModels, risk);
