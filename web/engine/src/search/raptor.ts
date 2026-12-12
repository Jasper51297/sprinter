/**
 * McRAPTOR over platform-level stops (decision D7). See docs/engine.md for the prose version.
 *
 * - Round k = journeys with exactly k rides (k − 1 transfers). Each platform keeps one "bag" of
 *   labels per round; a label is (arrival time, worst slack band) plus how it got there.
 * - A transfer happens only between platforms of one complex (station). It is resolved when
 *   boarding: from a label that arrived at platform p on trip A, trip B at platform q can be
 *   boarded only if `needed(p → q, A, B) ≤ departure(B) − arrival(A)` and B allows boarding.
 *   Staying on the same trip is never a transfer.
 * - Criteria: arrival (earlier is better), rounds (fewer), worst slack band (lower). A label is
 *   dropped when another *comparable* one in the same or an earlier round is at least as good
 *   on both. Two labels are comparable only when the trip they arrived on cannot matter:
 *   - same inbound mode (default change times and ticket gates depend on it). The time of
 *     day needs no class: the transfer models are FIFO-consistent (arriving earlier never
 *     makes you ready later, see transfer/personal.ts);
 *   - a label whose trip has an official rule that can make a change easier (designated
 *     connection, type 0/1/2) is never dropped for another trip's label, and a label whose trip
 *     has a rule that can make it harder (type 2/3) never drops another trip's label;
 *   The same rules hold for the trips being ridden in a pattern ("route bag"), and boarding also
 *   considers later trips of the pattern that have such a favourable rule further along.
 * - Runs for a query window board origin trains only inside the window (`lastOriginDeparture`),
 *   so a journey leaving after the window can never drop one leaving inside it.
 * - Range queries run once per origin departure, latest first, and keep their labels between
 *   runs (rRAPTOR): a journey that leaves later and arrives no later makes an earlier one
 *   pointless, so earlier runs only add what is genuinely new.
 * - Target pruning: a label that arrives no earlier, with no fewer rides and no better band than
 *   a journey already at the destination cannot lead anywhere better and is dropped.
 */
import type { SlackBand } from '../contracts.ts';
import { RULE_FAV, RULE_UNFAV, type Timetable } from './timetable.ts';

/** 0: slack ≥ 120 s, 1: 60–120 s, 2: 30–60 s, 3: 0–30 s. */
export function slackBand(slackS: number): SlackBand {
  return slackS >= 120 ? 0 : slackS >= 60 ? 1 : slackS >= 30 ? 2 : 3;
}

/** Seconds needed to change from platform `from` (trip inTrip, -1 = unknown) to `to` (outTrip). */
export type NeededFn = (
  from: number,
  to: number,
  inTrip: number,
  outTrip: number,
  at: number,
) => number | null;

export interface Label {
  readonly arr: number;
  readonly band: number;
  readonly round: number;
  readonly run: number;
  /** Platform where this label sits (where its last ride ended, or a seed's platform). */
  readonly platform: number;
  /** Trip of the last ride; for a seed the inbound trip (-1 when none or unknown). */
  readonly trip: number;
  readonly boardEvent: number;
  readonly alightEvent: number;
  readonly parent: Label | null;
  /** Seeds only: boarding from here is a transfer (apply the transfer model). */
  readonly viaTransfer: boolean;
  /** Departure of the first ride (for seeds: the seed time). */
  readonly dep: number;
  /** Comparability class: the inbound trip's mode. */
  readonly cls: number;
  /** RULE_FAV / RULE_UNFAV of the inbound trip at this platform. */
  readonly ruleFlags: number;
  /** Set when a better label replaced this one in its bag (internal bookkeeping). */
  dead: boolean;
}

export interface Seed {
  readonly platform: number;
  readonly time: number;
  readonly inboundTrip: number;
  readonly viaTransfer: boolean;
}

export interface SearchOptions {
  readonly tt: Timetable;
  readonly needed: NeededFn;
  /** Use the slack band as a criterion (pass 2). Without it every band is 0. */
  readonly useBand: boolean;
  readonly maxTrips: number;
  /** Destination complex (-1 when `targetEvent` is used). */
  readonly targetComplex: number;
  /** Diagnosis: the destination is "alighting at this stop event". */
  readonly targetEvent?: number;
  /** Complexes where no label is stored (the seeds' own station). */
  readonly skipComplexes: readonly number[];
  readonly excludeTrips?: ReadonlySet<number>;
  /** Diagnosis: in round 1 only these trips may be boarded. */
  readonly firstRoundTrips?: ReadonlySet<number>;
  /** Origin trains leaving after this are not boarded (the end of the query window). */
  readonly lastOriginDeparture?: number;
  /**
   * An upper bound on `needed` for any change no rule forbids (the largest official change
   * time). An arrival this much earlier on another train can make every change a designated
   * connection allows, so the later train's privilege no longer matters. Infinity = unknown.
   */
  readonly ruleHorizonS?: number;
  /**
   * Diagnosis: trips that must stay reachable even when an earlier trip of the same pattern is
   * catchable (the expected inbound train of `explainTransfer`).
   */
  readonly keepTrips?: ReadonlySet<number>;
  /**
   * Journey horizon: no train is boarded that leaves more than this after the latest start time
   * of the search (its seeds). Patterns with no trip between the run's start and that limit are
   * not scanned at all. Infinity (the default) = no horizon.
   */
  readonly horizonS?: number;
}

export interface SearchStats {
  runs: number;
  rounds: number;
  labels: number;
  /** Trips inside the time range the search tried to board (a deterministic measure of work). */
  boardings: number;
}

interface RouteEntry {
  tripPos: number;
  trip: number;
  band: number;
  parent: Label;
  boardEvent: number;
  dep: number;
}

/**
 * A label (cls, trip, flags, arrival) at a platform may replace another one there (arrival and
 * band are compared by the caller): same class, and the arriving trip cannot matter for a rule.
 * A favourable rule of b's train stops mattering when a arrived at least `horizon` earlier: a can
 * then make every change b's rule allows, with at least as much slack.
 */
function comparable(
  aCls: number,
  aTrip: number,
  aFlags: number,
  aArr: number,
  bCls: number,
  bTrip: number,
  bFlags: number,
  bArr: number,
  horizon: number,
): boolean {
  return (
    aCls === bCls &&
    (aTrip === bTrip ||
      ((aFlags & RULE_UNFAV) === 0 && ((bFlags & RULE_FAV) === 0 || bArr - aArr >= horizon)))
  );
}

export class McRaptor {
  readonly stats: SearchStats = { runs: 0, rounds: 0, labels: 0, boardings: 0 };
  private readonly bags: (Label[] | undefined)[][];
  private readonly targets: Label[][];
  private readonly skip: Uint8Array;
  private markedPrev: Uint8Array;
  private markedNext: Uint8Array;
  private markedPrevList: number[] = [];
  private markedNextList: number[] = [];
  /** Labels added in the previous / current round of this run, per complex. */
  private freshPrev: (Label[] | undefined)[];
  private freshNext: (Label[] | undefined)[];
  private readonly queuePos: Int32Array;
  /** Per pattern: the run its trip range [patLo, patHi) in patTrips was computed for. */
  private readonly patRun: Int32Array;
  private readonly patLo: Int32Array;
  private readonly patHi: Int32Array;
  /** Last position of a queued pattern at a station marked in the previous round. */
  private readonly queueLast: Int32Array;
  private queue: number[] = [];
  private readonly routeBag: RouteEntry[] = [];
  private run = 0;
  private seedPlatforms: number[] = [];
  private found: Label[] = [];
  private readonly lastOriginDeparture: number;
  private readonly horizon: number;
  /** Journey horizon (horizonS) and the resulting latest boarding time; see SearchOptions. */
  private readonly horizonS: number;
  private boardUntil = -Infinity;
  /** The earliest seed time of the current run: nothing earlier can be boarded in it. */
  private runStart = -Infinity;
  /** Some trips may not be boarded (excluded, or only some in round 1). */
  private readonly restricted: boolean;
  private readonly o: SearchOptions;
  // Hot option values, copied once: the options object comes in several shapes (optional
  // fields), and reading these from fields keeps the inner loops monomorphic.
  private readonly tt: Timetable;
  private readonly needed: NeededFn;
  private readonly useBand: boolean;
  private readonly keepTrips: ReadonlySet<number> | undefined;
  /** The target stop event, or -1 when the target is a complex. */
  private readonly targetEvent: number;
  private readonly targetComplex: number;

  constructor(o: SearchOptions) {
    this.o = o;
    const tt = o.tt;
    this.tt = tt;
    this.needed = o.needed;
    this.useBand = o.useBand;
    this.keepTrips = o.keepTrips;
    this.targetEvent = o.targetEvent ?? -1;
    this.targetComplex = o.targetComplex;
    const platforms = tt.snapshot.platforms.length;
    this.bags = Array.from(
      { length: o.maxTrips + 1 },
      () => new Array<Label[] | undefined>(platforms),
    );
    this.targets = Array.from({ length: o.maxTrips + 1 }, () => []);
    this.skip = new Uint8Array(tt.snapshot.complexes.length);
    for (const c of o.skipComplexes) {
      this.skip[c] = 1;
    }
    this.markedPrev = new Uint8Array(tt.snapshot.complexes.length);
    this.markedNext = new Uint8Array(tt.snapshot.complexes.length);
    this.freshPrev = new Array<Label[] | undefined>(tt.snapshot.complexes.length);
    this.freshNext = new Array<Label[] | undefined>(tt.snapshot.complexes.length);
    this.queuePos = new Int32Array(tt.patternCount).fill(-1);
    this.patRun = new Int32Array(tt.patternCount);
    this.patLo = new Int32Array(tt.patternCount);
    this.patHi = new Int32Array(tt.patternCount);
    this.queueLast = new Int32Array(tt.patternCount);
    this.lastOriginDeparture = o.lastOriginDeparture ?? Infinity;
    this.horizon = o.ruleHorizonS ?? Infinity;
    this.horizonS = o.horizonS ?? Infinity;
    this.restricted = o.excludeTrips !== undefined || o.firstRoundTrips !== undefined;
  }

  /** One run from these seeds. Returns the destination labels added in this run. */
  runFrom(seeds: readonly Seed[]): Label[] {
    this.run++;
    this.stats.runs++;
    this.found = [];
    const bags0 = this.bags[0] as (Label[] | undefined)[];
    for (const p of this.seedPlatforms) {
      bags0[p] = undefined;
    }
    this.seedPlatforms = [];
    let first = Infinity;
    let last = -Infinity;
    for (const s of seeds) {
      first = Math.min(first, s.time);
      last = Math.max(last, s.time);
    }
    this.runStart = first;
    this.boardUntil = Math.max(this.boardUntil, last + this.horizonS);
    for (const s of seeds) {
      const label: Label = {
        arr: s.time,
        band: 0,
        round: 0,
        run: this.run,
        platform: s.platform,
        trip: s.inboundTrip,
        boardEvent: -1,
        alightEvent: -1,
        parent: null,
        viaTransfer: s.viaTransfer,
        dep: s.time,
        cls: 0,
        ruleFlags: 0,
        dead: false,
      };
      (bags0[s.platform] ??= []).push(label);
      this.seedPlatforms.push(s.platform);
      this.mark(this.tt.platformComplex[s.platform] as number, label);
    }
    this.swapMarks();
    for (let k = 1; k <= this.o.maxTrips && this.markedPrevList.length > 0; k++) {
      this.stats.rounds++;
      this.round(k);
      this.swapMarks();
    }
    for (const c of this.markedPrevList) {
      this.markedPrev[c] = 0;
      this.freshPrev[c] = undefined;
    }
    this.markedPrevList = [];
    return this.found;
  }

  private mark(complex: number, label: Label): void {
    if (this.markedNext[complex] === 0) {
      this.markedNext[complex] = 1;
      this.markedNextList.push(complex);
      this.freshNext[complex] = [label];
    } else {
      (this.freshNext[complex] as Label[]).push(label);
    }
  }

  private swapMarks(): void {
    for (const c of this.markedPrevList) {
      this.markedPrev[c] = 0;
      this.freshPrev[c] = undefined;
    }
    const flags = this.markedPrev;
    this.markedPrev = this.markedNext;
    this.markedNext = flags;
    const fresh = this.freshPrev;
    this.freshPrev = this.freshNext;
    this.freshNext = fresh;
    this.markedPrevList = this.markedNextList;
    this.markedNextList = [];
  }

  private round(k: number): void {
    const tt = this.tt;
    for (const c of this.markedPrevList) {
      for (
        let i = tt.complexPlatStart[c] as number;
        i < (tt.complexPlatStart[c + 1] as number);
        i++
      ) {
        const q = tt.complexPlats[i] as number;
        for (let j = tt.platPatStart[q] as number; j < (tt.platPatStart[q + 1] as number); j++) {
          const pat = tt.platPatPattern[j] as number;
          // Only patterns with a trip in this run's time range (another day's trains cost
          // nothing). A platform's patterns are in order of their first departure.
          if ((tt.patStart[pat] as number) > this.boardUntil) {
            break;
          }
          if (!this.inRange(pat)) {
            continue;
          }
          const pos = tt.platPatPos[j] as number;
          const queued = this.queuePos[pat] as number;
          if (queued === -1) {
            this.queue.push(pat);
            this.queuePos[pat] = pos;
            this.queueLast[pat] = pos;
          } else {
            this.queuePos[pat] = Math.min(queued, pos);
            this.queueLast[pat] = Math.max(this.queueLast[pat] as number, pos);
          }
        }
      }
    }
    const queue = this.queue;
    this.queue = [];
    for (const pat of queue) {
      this.scanPattern(pat, this.queuePos[pat] as number, k);
      this.queuePos[pat] = -1;
    }
  }

  /**
   * True when pattern `pat` has a trip in this run's time range. Computes (once per run) the
   * trips that can matter: from the first that still leaves at or after the run's start
   * somewhere, up to the last that leaves before the horizon somewhere. Trips outside cannot be
   * boarded in this run (labels are never earlier than its start), so `board` searches only
   * these, whatever the number of days in the snapshot.
   */
  private inRange(pat: number): boolean {
    if (this.patRun[pat] !== this.run) {
      this.patRun[pat] = this.run;
      const tt = this.tt;
      let lo = tt.patTripStart[pat] as number;
      let hi = tt.patTripStart[pat + 1] as number;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if ((tt.tripMaxDep[tt.patTrips[mid] as number] as number) < this.runStart) {
          lo = mid + 1;
        } else {
          hi = mid;
        }
      }
      this.patLo[pat] = lo;
      hi = tt.patTripStart[pat + 1] as number;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if ((tt.tripMinDep[tt.patTrips[mid] as number] as number) <= this.boardUntil) {
          lo = mid + 1;
        } else {
          hi = mid;
        }
      }
      this.patHi[pat] = lo;
    }
    return (this.patLo[pat] as number) < (this.patHi[pat] as number);
  }

  private scanPattern(pat: number, start: number, k: number): void {
    const tt = this.tt;
    const s0 = tt.patStopStart[pat] as number;
    const n = (tt.patStopStart[pat + 1] as number) - s0;
    const routeBag = this.routeBag;
    routeBag.length = 0;
    const last = this.queueLast[pat] as number;
    for (let pos = start; pos < n; pos++) {
      if (routeBag.length === 0 && pos > last) {
        break; // nothing boarded, and no later stop where anything could board
      }
      const q = tt.patStops[s0 + pos] as number;
      const cq = tt.platformComplex[q] as number;
      for (const e of routeBag) {
        const ev = (tt.tripFirst[e.trip] as number) + pos;
        if (tt.dropOff[ev] === 0) {
          this.alight(k, e, ev, q, cq);
        }
      }
      // Board from the labels this run added at this station in the previous round (older
      // labels were extended in their own run or round already).
      const fresh = pos < n - 1 ? this.freshPrev[cq] : undefined;
      if (fresh !== undefined) {
        for (const label of fresh) {
          if (!label.dead) {
            this.board(label, pat, pos, q, k);
          }
        }
      }
    }
  }

  /** Earliest arrival at the destination of a journey that would make `label`'s extensions pointless. */
  private targetBound(k: number, band: number): number {
    let bound = Infinity;
    for (let j = 1; j <= k; j++) {
      for (const t of this.targets[j] as Label[]) {
        if (t.band <= band && t.arr < bound) {
          bound = t.arr;
        }
      }
    }
    return bound;
  }

  /** Try boarding trip at pattern index tp from `label`; returns the resulting band or -1. */
  private tryBoard(label: Label, tp: number, pos: number, q: number, k: number): number {
    const tt = this.tt;
    const trip = tt.patTrips[tp] as number;
    if (trip === label.trip) {
      return -1;
    }
    if (this.restricted) {
      const only = k === 1 ? this.o.firstRoundTrips : undefined;
      if (this.o.excludeTrips?.has(trip) === true || (only !== undefined && !only.has(trip))) {
        return -1;
      }
    }
    const ev = (tt.tripFirst[trip] as number) + pos;
    if (tt.pickup[ev] !== 0) {
      return -1;
    }
    let band = label.band;
    const dep = tt.departure[ev] as number;
    // Past the journey horizon, or (from the origin) past the window: later trips leave later.
    if (
      dep > this.boardUntil ||
      (label.trip < 0 && !label.viaTransfer && dep > this.lastOriginDeparture)
    ) {
      return -2;
    }
    this.stats.boardings++;
    if (label.trip >= 0 || label.viaTransfer) {
      const needed = this.needed(label.platform, q, label.trip, trip, label.arr);
      const slack = needed === null ? NaN : dep - label.arr - needed;
      // `!(slack >= 0)` also refuses NaN: never accept a transfer the model cannot justify.
      if (!(slack >= 0)) {
        return -1;
      }
      band = this.useBand ? Math.max(band, slackBand(slack)) : band;
    }
    this.addRoute(tp, trip, band, label, ev, pos);
    return band;
  }

  private board(label: Label, pat: number, pos: number, q: number, k: number): void {
    const tt = this.tt;
    // Only the trips of this run's time range (see inRange; computed when the pattern was queued).
    const end = this.patHi[pat] as number;
    let lo = this.patLo[pat] as number;
    let hi = end;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (
        (tt.departure[(tt.tripFirst[tt.patTrips[mid] as number] as number) + pos] as number) <
        label.arr
      ) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    // 1. The earliest catchable trip. From the origin that is all: later departures have
    //    their own run. After a transfer, later trips too while they improve the band, until
    //    one reaches the label's own band without a rule that could hurt it further along.
    const transfer = label.trip >= 0 || label.viaTransfer;
    let tp = lo;
    for (; tp < end; tp++) {
      const band = this.tryBoard(label, tp, pos, q, k);
      if (band === -2) {
        return; // past the horizon (or the window), and later trips leave later still
      }
      if (band < 0) {
        continue;
      }
      if (
        !transfer ||
        (band <= label.band && (tt.unfavUntil[tt.patTrips[tp] as number] as number) <= pos)
      ) {
        break;
      }
    }
    if (!transfer) {
      return;
    }
    // Diagnosis: also board a trip that must stay reachable, if it is later on this pattern.
    if (this.keepTrips !== undefined) {
      for (let next = tp + 1; next < end; next++) {
        if (
          this.keepTrips.has(tt.patTrips[next] as number) &&
          this.tryBoard(label, next, pos, q, k) === -2
        ) {
          break;
        }
      }
    }
    // 2. Later trips with a favourable official rule further along (e.g. a designated
    //    connection the earlier trip does not have), while they can still beat the destination.
    //    Trips far enough behind the boarded one at every later stop (the rule horizon) can't
    //    gain anything from a designated connection, nor can any trip after them (no overtaking).
    const first = tt.patTrips[tp] as number;
    const stops = (tt.patStopStart[pat + 1] as number) - (tt.patStopStart[pat] as number);
    let bound = -1;
    for (let next = tp + 1; next < end; next++) {
      next = tt.nextFav[(tt.tripFirst[tt.patTrips[next] as number] as number) + pos] as number;
      if (next >= end) {
        break;
      }
      const trip = tt.patTrips[next] as number;
      if (this.behind(first, trip, pos, stops - 1, false)) {
        break;
      }
      if (bound < 0) {
        bound = this.targetBound(k, label.band);
      }
      if ((tt.departure[(tt.tripFirst[trip] as number) + pos] as number) >= bound) {
        break;
      }
      if (this.tryBoard(label, next, pos, q, k) === -2) {
        break;
      }
    }
  }

  /**
   * True when `later` arrives at least the rule horizon after `earlier` at every stop after
   * `pos` up to `last` (only at its favourable-rule stops when `favOnly`).
   */
  private behind(
    earlier: number,
    later: number,
    pos: number,
    last: number,
    favOnly: boolean,
  ): boolean {
    const tt = this.tt;
    if (this.horizon === Infinity) {
      return false;
    }
    const a = tt.tripFirst[earlier] as number;
    const b = tt.tripFirst[later] as number;
    for (let s = pos + 1; s <= last; s++) {
      if (favOnly && ((tt.eventRuleFlags[b + s] as number) & RULE_FAV) === 0) {
        continue;
      }
      if ((tt.arrival[b + s] as number) - (tt.arrival[a + s] as number) < this.horizon) {
        return false;
      }
    }
    return true;
  }

  /** An entry on `earlier` may replace one on `later` from `pos` on (rules can't matter). */
  private covers(earlier: number, later: number, pos: number): boolean {
    const tt = this.tt;
    if (earlier === later) {
      return true;
    }
    if (this.keepTrips?.has(later) === true) {
      return false;
    }
    if ((tt.unfavUntil[earlier] as number) > pos) {
      return false;
    }
    const favUntil = tt.favUntil[later] as number;
    return favUntil <= pos || this.behind(earlier, later, pos, favUntil, true);
  }

  private addRoute(
    tripPos: number,
    trip: number,
    band: number,
    parent: Label,
    boardEvent: number,
    pos: number,
  ): void {
    const tt = this.tt;
    const origin = parent.round === 0 && !parent.viaTransfer && parent.trip < 0;
    const dep = origin ? (tt.departure[boardEvent] as number) : parent.dep;
    // An entry on an earlier (or the same) trip replaces one on a later trip from here on,
    // unless the later trip has a favourable rule further along that could still matter, or
    // the earlier one an unfavourable one (then the arriving trip can matter).
    const bag = this.routeBag;
    for (const e of bag) {
      if (e.tripPos <= tripPos && e.band <= band && this.covers(e.trip, trip, pos)) {
        return;
      }
    }
    let w = 0;
    for (const e of bag) {
      const replaced = tripPos <= e.tripPos && band <= e.band && this.covers(trip, e.trip, pos);
      if (!replaced) {
        bag[w++] = e;
      }
    }
    bag.length = w;
    bag.push({ tripPos, trip, band, parent, boardEvent, dep });
  }

  private dominatedAtTarget(arr: number, band: number, k: number): boolean {
    for (let j = 1; j <= k; j++) {
      for (const t of this.targets[j] as Label[]) {
        if (t.arr <= arr && t.band <= band) {
          return true;
        }
      }
    }
    return false;
  }

  private alight(k: number, e: RouteEntry, ev: number, q: number, cq: number): void {
    if (this.skip[cq] === 1) {
      return;
    }
    const tt = this.tt;
    const arr = tt.arrival[ev] as number;
    const atTarget = this.targetEvent < 0 ? cq === this.targetComplex : ev === this.targetEvent;
    if (this.dominatedAtTarget(arr, e.band, k)) {
      return;
    }
    if (atTarget) {
      const label = this.label(k, e, ev, q, arr, 0, 0);
      this.targets[k] = (this.targets[k] as Label[]).filter(
        (t) => !(arr <= t.arr && e.band <= t.band),
      );
      (this.targets[k] as Label[]).push(label);
      this.found.push(label);
      return;
    }
    // Labels of different inbound modes are not compared (default change times and gates
    // depend on the mode). Time of day needs no class: the transfer models are FIFO-consistent.
    const cls = tt.tripModeIdx[e.trip] as number;
    const ruleFlags = tt.eventRuleFlags[ev] as number;
    for (let j = 0; j <= k; j++) {
      const bag = (this.bags[j] as (Label[] | undefined)[])[q];
      if (bag !== undefined) {
        for (const l of bag) {
          if (
            l.arr <= arr &&
            l.band <= e.band &&
            comparable(l.cls, l.trip, l.ruleFlags, l.arr, cls, e.trip, ruleFlags, arr, this.horizon)
          ) {
            return;
          }
        }
      }
    }
    const bags = this.bags[k] as (Label[] | undefined)[];
    const label = this.label(k, e, ev, q, arr, cls, ruleFlags);
    const bag = bags[q];
    if (bag === undefined) {
      bags[q] = [label];
    } else {
      let w = 0;
      for (const l of bag) {
        if (!(
          arr <= l.arr &&
          e.band <= l.band &&
          comparable(cls, e.trip, ruleFlags, arr, l.cls, l.trip, l.ruleFlags, l.arr, this.horizon)
        )) {
          bag[w++] = l;
        } else {
          l.dead = true;
        }
      }
      bag.length = w;
      bag.push(label);
    }
    this.mark(cq, label);
  }

  private label(
    k: number,
    e: RouteEntry,
    ev: number,
    q: number,
    arr: number,
    cls: number,
    ruleFlags: number,
  ): Label {
    this.stats.labels++;
    return {
      arr,
      band: e.band,
      round: k,
      run: this.run,
      platform: q,
      trip: e.trip,
      boardEvent: e.boardEvent,
      alightEvent: ev,
      parent: e.parent,
      viaTransfer: false,
      dep: e.dep,
      cls,
      ruleFlags,
      dead: false,
    };
  }
}
