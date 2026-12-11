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
 *   - same inbound mode (default change times and ticket gates depend on it), and the same
 *     time-of-day bucket where calibration makes the change time depend on it;
 *   - a label whose trip has an official rule that can make a change easier (designated
 *     connection, type 0/1/2) is never dropped for another trip's label, and a label whose trip
 *     has a rule that can make it harder (type 2/3) never drops another trip's label;
 *   - a journey leaving after the query window never drops one leaving inside it.
 *   The same rules hold for the trips being ridden in a pattern ("route bag"), and boarding also
 *   considers later trips of the pattern that have such a favourable rule further along.
 * - Range queries run once per origin departure, latest first, and keep their labels between
 *   runs (rRAPTOR): a journey that leaves later and arrives no later makes an earlier one
 *   pointless, so earlier runs only add what is genuinely new.
 * - Target pruning: a label that arrives no earlier, with no fewer rides and no better band than
 *   a journey already at the destination cannot lead anywhere better and is dropped.
 */
import type { SlackBand } from '../contracts.ts';
import { timeBucket } from '../time/amsterdam.ts';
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
  /** Comparability class: inbound mode, and the time bucket where calibration needs it. */
  readonly cls: number;
  /** RULE_FAV / RULE_UNFAV of the inbound trip at this platform. */
  readonly ruleFlags: number;
  /** The first ride leaves the origin after the query window. */
  readonly outside: boolean;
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
  /** Last departure time of the query window (journeys leaving later never beat earlier ones). */
  readonly windowEnd?: number;
  /** Complexes (1) where calibration makes the change time depend on the time-of-day bucket. */
  readonly bucketComplexes?: Uint8Array;
}

export interface SearchStats {
  runs: number;
  rounds: number;
  labels: number;
}

interface RouteEntry {
  tripPos: number;
  trip: number;
  band: number;
  parent: Label;
  boardEvent: number;
  dep: number;
  outside: boolean;
}

const BUCKET_INDEX = { 'weekday-peak': 0, 'weekday-offpeak': 1, weekend: 2 } as const;

type Comparable = Pick<Label, 'cls' | 'outside' | 'trip' | 'ruleFlags'>;

/** a may replace b in a stop bag (same platform; arrival and band compared by the caller). */
function comparable(a: Comparable, b: Comparable): boolean {
  return (
    a.cls === b.cls &&
    (!a.outside || b.outside) &&
    (a.trip === b.trip || ((b.ruleFlags & RULE_FAV) === 0 && (a.ruleFlags & RULE_UNFAV) === 0))
  );
}

export class McRaptor {
  readonly stats: SearchStats = { runs: 0, rounds: 0, labels: 0 };
  private readonly bags: (Label[] | undefined)[][];
  private readonly targets: Label[][];
  private readonly skip: Uint8Array;
  private markedPrev: Uint8Array;
  private markedNext: Uint8Array;
  private markedPrevList: number[] = [];
  private markedNextList: number[] = [];
  private readonly queuePos: Int32Array;
  private queue: number[] = [];
  private readonly routeBag: RouteEntry[] = [];
  private run = 0;
  private seedPlatforms: number[] = [];
  private found: Label[] = [];
  private readonly windowEnd: number;
  private readonly o: SearchOptions;

  constructor(o: SearchOptions) {
    this.o = o;
    const tt = o.tt;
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
    this.queuePos = new Int32Array(tt.patternCount).fill(-1);
    this.windowEnd = o.windowEnd ?? Infinity;
  }

  /** Every destination label of every run so far, per round (the current Pareto bags). */
  targetLabels(): readonly Label[] {
    return this.targets.flat();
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
        outside: false,
      };
      (bags0[s.platform] ??= []).push(label);
      this.seedPlatforms.push(s.platform);
      this.mark(this.o.tt.platformComplex[s.platform] as number);
    }
    this.swapMarks();
    for (let k = 1; k <= this.o.maxTrips && this.markedPrevList.length > 0; k++) {
      this.stats.rounds++;
      this.round(k);
      this.swapMarks();
    }
    for (const c of this.markedPrevList) {
      this.markedPrev[c] = 0;
    }
    this.markedPrevList = [];
    return this.found;
  }

  private mark(complex: number): void {
    if (this.markedNext[complex] === 0) {
      this.markedNext[complex] = 1;
      this.markedNextList.push(complex);
    }
  }

  private swapMarks(): void {
    for (const c of this.markedPrevList) {
      this.markedPrev[c] = 0;
    }
    const flags = this.markedPrev;
    this.markedPrev = this.markedNext;
    this.markedNext = flags;
    this.markedPrevList = this.markedNextList;
    this.markedNextList = [];
  }

  private round(k: number): void {
    const tt = this.o.tt;
    for (const c of this.markedPrevList) {
      for (
        let i = tt.complexPlatStart[c] as number;
        i < (tt.complexPlatStart[c + 1] as number);
        i++
      ) {
        const q = tt.complexPlats[i] as number;
        for (let j = tt.platPatStart[q] as number; j < (tt.platPatStart[q + 1] as number); j++) {
          const pat = tt.platPatPattern[j] as number;
          const pos = tt.platPatPos[j] as number;
          const queued = this.queuePos[pat] as number;
          if (queued === -1) {
            this.queue.push(pat);
            this.queuePos[pat] = pos;
          } else if (pos < queued) {
            this.queuePos[pat] = pos;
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

  private scanPattern(pat: number, start: number, k: number): void {
    const tt = this.o.tt;
    const s0 = tt.patStopStart[pat] as number;
    const n = (tt.patStopStart[pat + 1] as number) - s0;
    const routeBag = this.routeBag;
    routeBag.length = 0;
    const prevBags = this.bags[k - 1] as (Label[] | undefined)[];
    for (let pos = start; pos < n; pos++) {
      const q = tt.patStops[s0 + pos] as number;
      const cq = tt.platformComplex[q] as number;
      for (const e of routeBag) {
        const ev = (tt.tripFirst[e.trip] as number) + pos;
        if (tt.dropOff[ev] === 0) {
          this.alight(k, e, ev, q, cq);
        }
      }
      if (pos < n - 1 && this.markedPrev[cq] === 1) {
        for (
          let i = tt.complexPlatStart[cq] as number;
          i < (tt.complexPlatStart[cq + 1] as number);
          i++
        ) {
          const bag = prevBags[tt.complexPlats[i] as number];
          if (bag !== undefined) {
            for (const label of bag) {
              if (label.run === this.run) {
                this.board(label, pat, pos, q, k);
              }
            }
          }
        }
      }
    }
  }

  /** Earliest arrival at the destination of a journey that would make `label`'s extensions pointless. */
  private targetBound(k: number, band: number, outside: boolean): number {
    let bound = Infinity;
    for (let j = 1; j <= k; j++) {
      for (const t of this.targets[j] as Label[]) {
        if (t.band <= band && (!t.outside || outside) && t.arr < bound) {
          bound = t.arr;
        }
      }
    }
    return bound;
  }

  /** Try boarding trip at pattern index tp from `label`; returns the resulting band or -1. */
  private tryBoard(label: Label, tp: number, pos: number, q: number, k: number): number {
    const tt = this.o.tt;
    const trip = tt.patTrips[tp] as number;
    const only = k === 1 ? this.o.firstRoundTrips : undefined;
    if (
      trip === label.trip ||
      this.o.excludeTrips?.has(trip) === true ||
      (only !== undefined && !only.has(trip))
    ) {
      return -1;
    }
    const ev = (tt.tripFirst[trip] as number) + pos;
    if (tt.pickup[ev] !== 0) {
      return -1;
    }
    let band = label.band;
    if (label.trip >= 0 || label.viaTransfer) {
      const needed = this.o.needed(label.platform, q, label.trip, trip, label.arr);
      const slack = needed === null ? NaN : (tt.departure[ev] as number) - label.arr - needed;
      // `!(slack >= 0)` also refuses NaN: never accept a transfer the model cannot justify.
      if (!(slack >= 0)) {
        return -1;
      }
      band = this.o.useBand ? Math.max(band, slackBand(slack)) : band;
    }
    this.addRoute(tp, trip, band, label, ev, pos);
    return band;
  }

  private board(label: Label, pat: number, pos: number, q: number, k: number): void {
    const tt = this.o.tt;
    const end = tt.patTripStart[pat + 1] as number;
    let lo = tt.patTripStart[pat] as number;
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
    // 2. Later trips with a favourable official rule further along (e.g. a designated
    //    connection the earlier trip does not have), while they can still beat the destination.
    const bound = this.targetBound(k, label.band, label.outside);
    for (let next = tp + 1; next < end; next++) {
      next = tt.nextFav[(tt.tripFirst[tt.patTrips[next] as number] as number) + pos] as number;
      if (next >= end) {
        break;
      }
      const trip = tt.patTrips[next] as number;
      if ((tt.departure[(tt.tripFirst[trip] as number) + pos] as number) >= bound) {
        break;
      }
      this.tryBoard(label, next, pos, q, k);
    }
  }

  private addRoute(
    tripPos: number,
    trip: number,
    band: number,
    parent: Label,
    boardEvent: number,
    pos: number,
  ): void {
    const tt = this.o.tt;
    const origin = parent.round === 0 && !parent.viaTransfer && parent.trip < 0;
    const dep = origin ? (tt.departure[boardEvent] as number) : parent.dep;
    const outside = origin ? dep > this.windowEnd : parent.outside;
    const fav = (t: number) => (tt.favUntil[t] as number) > pos;
    const unfav = (t: number) => (tt.unfavUntil[t] as number) > pos;
    /** A (earlier or same trip) may replace B on this pattern from here on. */
    const covers = (
      aPos: number,
      aTrip: number,
      aBand: number,
      aOut: boolean,
      bPos: number,
      bTrip: number,
      bBand: number,
      bOut: boolean,
    ) =>
      aPos <= bPos &&
      aBand <= bBand &&
      (!aOut || bOut) &&
      (aTrip === bTrip || (!fav(bTrip) && !unfav(aTrip)));
    const bag = this.routeBag;
    for (const e of bag) {
      if (covers(e.tripPos, e.trip, e.band, e.outside, tripPos, trip, band, outside)) {
        return;
      }
    }
    let w = 0;
    for (const e of bag) {
      if (!covers(tripPos, trip, band, outside, e.tripPos, e.trip, e.band, e.outside)) {
        bag[w++] = e;
      }
    }
    bag.length = w;
    bag.push({ tripPos, trip, band, parent, boardEvent, dep, outside });
  }

  private dominatedAtTarget(arr: number, band: number, k: number, outside: boolean): boolean {
    for (let j = 1; j <= k; j++) {
      for (const t of this.targets[j] as Label[]) {
        if (t.arr <= arr && t.band <= band && (!t.outside || outside)) {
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
    const tt = this.o.tt;
    const arr = tt.arrival[ev] as number;
    const atTarget =
      this.o.targetEvent === undefined ? cq === this.o.targetComplex : ev === this.o.targetEvent;
    if (this.dominatedAtTarget(arr, e.band, k, e.outside)) {
      return;
    }
    if (atTarget) {
      const label = this.label(k, e, ev, q, arr, 0, 0);
      this.targets[k] = (this.targets[k] as Label[]).filter(
        (t) => !(arr <= t.arr && e.band <= t.band && (!e.outside || t.outside)),
      );
      (this.targets[k] as Label[]).push(label);
      this.found.push(label);
      return;
    }
    const bucketed = this.o.bucketComplexes?.[cq] === 1;
    const cls =
      (tt.tripModeIdx[e.trip] as number) * 4 + (bucketed ? BUCKET_INDEX[timeBucket(arr)] + 1 : 0);
    const ruleFlags = tt.eventRuleFlags[ev] as number;
    const candidate = { arr, band: e.band, trip: e.trip, cls, ruleFlags, outside: e.outside };
    for (let j = 0; j <= k; j++) {
      const bag = (this.bags[j] as (Label[] | undefined)[])[q];
      if (bag !== undefined) {
        for (const l of bag) {
          if (l.arr <= arr && l.band <= e.band && comparable(l, candidate)) {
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
        if (!(arr <= l.arr && e.band <= l.band && comparable(label, l))) {
          bag[w++] = l;
        }
      }
      bag.length = w;
      bag.push(label);
    }
    this.mark(cq);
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
      outside: e.outside,
    };
  }
}
