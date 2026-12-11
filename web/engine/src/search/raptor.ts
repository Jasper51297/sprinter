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
 *   dropped when another one in the same or an earlier round is at least as good on both.
 * - Range queries run once per origin departure, latest first, and keep their labels between
 *   runs (rRAPTOR): a journey that leaves later and arrives no later makes an earlier one
 *   pointless, so earlier runs only add what is genuinely new.
 * - Target pruning: a label that arrives no earlier, with no fewer rides and no better band than
 *   a journey already at the destination cannot lead anywhere better and is dropped.
 */
import type { SlackBand } from '../contracts.ts';
import type { Timetable } from './timetable.ts';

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
    const transfer = label.trip >= 0 || label.viaTransfer;
    const only = k === 1 ? this.o.firstRoundTrips : undefined;
    let best = 4;
    for (let tp = lo; tp < end; tp++) {
      const trip = tt.patTrips[tp] as number;
      if (
        trip === label.trip ||
        this.o.excludeTrips?.has(trip) === true ||
        (only !== undefined && !only.has(trip))
      ) {
        continue;
      }
      const ev = (tt.tripFirst[trip] as number) + pos;
      if (tt.pickup[ev] !== 0) {
        continue;
      }
      let band = label.band;
      if (transfer) {
        const needed = this.o.needed(label.platform, q, label.trip, trip, label.arr);
        const slack = needed === null ? -1 : (tt.departure[ev] as number) - label.arr - needed;
        if (slack < 0) {
          continue;
        }
        band = this.o.useBand ? Math.max(band, slackBand(slack)) : band;
      }
      if (band < best) {
        best = band;
        this.addRoute(tp, trip, band, label, ev);
      }
      if (band <= label.band) {
        break;
      }
    }
  }

  private addRoute(
    tripPos: number,
    trip: number,
    band: number,
    parent: Label,
    boardEvent: number,
  ): void {
    const bag = this.routeBag;
    for (const e of bag) {
      if (e.tripPos <= tripPos && e.band <= band) {
        return;
      }
    }
    let w = 0;
    for (const e of bag) {
      if (!(tripPos <= e.tripPos && band <= e.band)) {
        bag[w++] = e;
      }
    }
    bag.length = w;
    const dep =
      parent.round === 0 && !parent.viaTransfer && parent.trip < 0
        ? (this.o.tt.departure[boardEvent] as number)
        : parent.dep;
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
    const arr = this.o.tt.arrival[ev] as number;
    const atTarget =
      this.o.targetEvent === undefined ? cq === this.o.targetComplex : ev === this.o.targetEvent;
    if (this.dominatedAtTarget(arr, e.band, k)) {
      return;
    }
    if (atTarget) {
      const bag = this.targets[k] as Label[];
      this.targets[k] = bag.filter((t) => !(arr <= t.arr && e.band <= t.band));
      const label = this.label(k, e, ev, q, arr);
      (this.targets[k] as Label[]).push(label);
      this.found.push(label);
      return;
    }
    for (let j = 0; j <= k; j++) {
      const bag = (this.bags[j] as (Label[] | undefined)[])[q];
      if (bag !== undefined) {
        for (const l of bag) {
          if (l.arr <= arr && l.band <= e.band) {
            return;
          }
        }
      }
    }
    const bags = this.bags[k] as (Label[] | undefined)[];
    const label = this.label(k, e, ev, q, arr);
    const bag = bags[q];
    if (bag === undefined) {
      bags[q] = [label];
    } else {
      let w = 0;
      for (const l of bag) {
        if (!(arr <= l.arr && e.band <= l.band)) {
          bag[w++] = l;
        }
      }
      bag.length = w;
      bag.push(label);
    }
    this.mark(cq);
  }

  private label(k: number, e: RouteEntry, ev: number, q: number, arr: number): Label {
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
    };
  }
}
