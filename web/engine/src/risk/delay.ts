/**
 * Looking up and integrating the empirical arrival-delay histograms of the DelayModel
 * (docs/risk-model.md). Entries are pooled hierarchically; the engine takes the most specific
 * one with enough samples: series+station+bucket → station+bucket → station → global.
 */
import type { DelayEntry, DelayModel } from '@sprinter/contracts';
import type { TimeBucket } from '../time/amsterdam.ts';
import { normalCdf } from './normal.ts';

/** An entry is used only with at least this many samples (the global entry is the last resort). */
export const MIN_SAMPLES = 30;

export interface DelayKey {
  readonly series: string | null;
  readonly station: string | null;
  readonly bucket: TimeBucket;
}

/** Train series: 3567 → '3500', 28527 → '28500'; null for a missing or non-numeric number. */
export function seriesOf(trainNumber: string | null): string | null {
  return trainNumber !== null && /^\d+$/.test(trainNumber)
    ? String(Math.floor(Number(trainNumber) / 100) * 100)
    : null;
}

const keyOf = (
  level: string,
  series: string | null,
  station: string | null,
  bucket: string | null,
) => `${level}|${series ?? ''}|${station ?? ''}|${bucket ?? ''}`;

/** Delays are recorded in whole minutes. */
const MINUTE_S = 60;

export class DelayIndex {
  private readonly entries = new Map<string, DelayEntry>();
  private readonly cache = new WeakMap<DelayEntry, readonly (readonly [number, number])[]>();

  readonly model: DelayModel;

  constructor(model: DelayModel) {
    this.model = model;
    for (const e of model.entries) {
      this.entries.set(keyOf(e.level, e.series, e.station, e.bucket), e);
    }
  }

  private usable(key: string): DelayEntry | undefined {
    const entry = this.entries.get(key);
    return entry !== undefined && entry.n >= MIN_SAMPLES ? entry : undefined;
  }

  /** The most specific entry with enough samples, else the global entry, else null. */
  select(key: DelayKey): DelayEntry | null {
    const { series, station, bucket } = key;
    const global = this.entries.get(keyOf('global', null, null, null));
    return (
      (series !== null && station !== null
        ? this.usable(keyOf('series_station_bucket', series, station, bucket))
        : undefined) ??
      (station === null
        ? undefined
        : (this.usable(keyOf('station_bucket', null, station, bucket)) ??
          this.usable(keyOf('station', null, station, null)))) ??
      (global !== undefined && global.n > 0 ? global : null)
    );
  }

  /** Share of arrivals at this station (and bucket) on another platform than planned. */
  platformChange(key: DelayKey): number | null {
    if (key.station === null) {
      return null;
    }
    const candidates = [
      this.usable(keyOf('station_bucket', null, key.station, key.bucket)),
      this.usable(keyOf('station', null, key.station, null)),
    ];
    for (const entry of candidates) {
      if (entry !== undefined && entry.p_platform_change !== null) {
        return entry.p_platform_change;
      }
    }
    return null;
  }

  /**
   * The histogram as whole-minute values: [delay value, probability]. The archive records whole
   * minutes (early arrivals as 0), so every sample sits on a minute. A bin 60 s wide is a point
   * mass at its lower edge; a wider bin spreads its share evenly over the whole minutes it
   * contains (lower, lower + 60, …, upper − 60). Cached per entry.
   */
  private values(entry: DelayEntry): readonly (readonly [number, number])[] {
    let cached = this.cache.get(entry);
    if (cached === undefined) {
      const edges = this.model.bin_edges_s;
      const list: [number, number][] = [];
      entry.arrival_delay_counts.forEach((count, b) => {
        const lo = edges[b] as number;
        const hi = edges[b + 1] as number;
        const minutes: number[] = [];
        for (let v = lo; v < hi; v += MINUTE_S) {
          minutes.push(v);
        }
        if (count > 0) {
          for (const v of minutes) {
            list.push([v, count / entry.n / minutes.length]);
          }
        }
      });
      cached = list;
      this.cache.set(entry, cached);
    }
    return cached;
  }

  /**
   * P(D + E ≤ slack): D is the inbound delay in whole minutes (see `values`); E is normal with
   * mean 0 and standard deviation `sigmaS` (model error plus the ±30 s rounding of minutes).
   */
  pMake(entry: DelayEntry, slackS: number, sigmaS: number): number {
    let p = 0;
    for (const [delay, weight] of this.values(entry)) {
      p += weight * normalCdf((slackS - delay) / sigmaS);
    }
    return Math.min(1, Math.max(0, p));
  }

  /** Variance of D, to tell whether delay or model error dominates. */
  delayVariance(entry: DelayEntry): number {
    let mean = 0;
    let second = 0;
    for (const [delay, weight] of this.values(entry)) {
      mean += weight * delay;
      second += weight * delay * delay;
    }
    return second - mean * mean;
  }
}
