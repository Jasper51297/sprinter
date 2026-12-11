/**
 * Looking up and integrating the empirical arrival-delay histograms of the DelayModel
 * (docs/risk-model.md). Entries are pooled hierarchically; the engine takes the most specific
 * one with enough samples: series+station+bucket → station+bucket → station → global.
 */
import type { DelayEntry, DelayModel } from '@sprinter/contracts';
import type { TimeBucket } from '../time/amsterdam.ts';
import { GAUSS_LEGENDRE_5, normalCdf } from './normal.ts';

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

export class DelayIndex {
  private readonly entries = new Map<string, DelayEntry>();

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

  /** Bins as [lower edge, upper edge, weight]; weight = share of samples. */
  private bins(entry: DelayEntry): [number, number, number][] {
    const edges = this.model.bin_edges_s;
    return entry.arrival_delay_counts.map((count, b) => [
      edges[b] as number,
      edges[b + 1] as number,
      count / entry.n,
    ]);
  }

  /**
   * P(D + E ≤ slack): D is the inbound delay, uniform within each histogram bin; E is normal
   * with mean 0 and standard deviation `sigmaS`. 5-point Gauss–Legendre quadrature per bin.
   */
  pMake(entry: DelayEntry, slackS: number, sigmaS: number): number {
    let p = 0;
    for (const [lo, hi, weight] of this.bins(entry)) {
      if (weight === 0) {
        continue;
      }
      const mid = (lo + hi) / 2;
      const half = (hi - lo) / 2;
      let inner = 0;
      for (const [node, w] of GAUSS_LEGENDRE_5) {
        inner += (w / 2) * normalCdf((slackS - (mid + half * node)) / sigmaS);
      }
      p += weight * inner;
    }
    return Math.min(1, Math.max(0, p));
  }

  /** Variance of D (a mixture of uniform bins), to tell whether delay or model error dominates. */
  delayVariance(entry: DelayEntry): number {
    let mean = 0;
    let second = 0;
    for (const [lo, hi, weight] of this.bins(entry)) {
      const mid = (lo + hi) / 2;
      const half = (hi - lo) / 2;
      mean += weight * mid;
      second += weight * (mid * mid + (half * half) / 3);
    }
    return second - mean * mean;
  }
}
