/**
 * Fixture DSL: describe a small network in a few lines and get a TimetableSnapshot (and station
 * artefacts) without touching Arrow, Python or real data. Used by the engine, verify and UI
 * streams for unit tests.
 *
 *   const net = network()
 *     .station('ut', 'Utrecht Centraal', ['5a', '11a'])
 *     .station('asd', 'Amsterdam Centraal', ['4'])
 *     .trip('IC 3567', [['ut', '5a', '14:31', '14:33'], ['asd', '4', '15:00']])
 *     .walk('ut', '5a', '11a', { horizontal_m: 120, stairs_down_rise_m: 6, stairs_up_rise_m: 6 })
 *     .build();
 *
 * Times are GTFS-style 'HH:MM[:SS]' on the service date and may exceed 24:00. The DSL uses a
 * fixed UTC offset (default +1, Dutch winter time) and has no DST: DST handling belongs to the
 * Python snapshot builder, which is tested on DST days. Station keys become complex ids
 * 'stoparea:<key>'; platforms become '<key>-<code>' ('<key>-m' for metro stops without a code).
 */
import type { ModeConfig, PathFeatures, StationArtefact } from '@sprinter/contracts';
import type {
  ChangeRule,
  Complex,
  Epoch,
  Mode,
  Platform,
  Route,
  ServiceDate,
  StopEvents,
  TimetableSnapshot,
  Trip,
} from '../contracts.ts';

/** Mirrors config/modes.yaml (rail + metro enabled). A test keeps the two in sync. */
export const TEST_MODE_CONFIG: ModeConfig = {
  format_version: 1,
  cross_mode_change_s: 300,
  modes: [
    {
      mode: 'rail',
      enabled: true,
      gtfs_route_types: [2],
      conservative_change_s: 180,
      door_close_lead_s: 20,
      door_close_lead_verified: true,
      source_note: 'test copy of config/modes.yaml',
    },
    {
      mode: 'metro',
      enabled: true,
      gtfs_route_types: [1],
      conservative_change_s: 120,
      door_close_lead_s: 20,
      door_close_lead_verified: false,
      source_note: 'test copy of config/modes.yaml',
    },
  ],
};

/** Days since 1970-01-01 for a proleptic Gregorian date (H. Hinnant's algorithm; no Date). */
export function daysFromCivil(year: number, month: number, day: number): number {
  const y = month <= 2 ? year - 1 : year;
  const era = Math.floor(y / 400);
  const yoe = y - era * 400;
  const doy = Math.floor((153 * (month + (month > 2 ? -3 : 9)) + 2) / 5) + day - 1;
  const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146097 + doe - 719468;
}

/** Seconds of a GTFS-style time 'HH:MM' or 'HH:MM:SS' (hours may exceed 23). */
export function gtfsSeconds(value: string): number {
  const match = /^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?$/.exec(value);
  if (match === null) {
    throw new Error(`not a GTFS time: '${value}'`);
  }
  return Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3] ?? 0);
}

/** Epoch of local midnight (= noon − 12 h on non-DST days) for a fixed UTC offset in hours. */
export function serviceDayOrigin(serviceDate: ServiceDate, utcOffsetH: number): Epoch {
  const match = /^(\d{4})(\d{2})(\d{2})$/.exec(serviceDate);
  if (match === null) {
    throw new Error(`service date must be YYYYMMDD, got '${serviceDate}'`);
  }
  const days = daysFromCivil(Number(match[1]), Number(match[2]), Number(match[3]));
  return days * 86400 - utcOffsetH * 3600;
}

/** One stop: [station, platform code (null for metro), arrival] or [..., arrival, departure]. */
export type DslStop =
  | readonly [station: string, platform: string | null, time: string]
  | readonly [station: string, platform: string | null, arrival: string, departure: string];

export interface StationOptions {
  readonly mode?: Mode;
  readonly iffCode?: string;
  readonly standardChangeS?: number;
  readonly lat?: number;
  readonly lon?: number;
}

export interface TripOptions {
  readonly mode?: Mode;
  readonly serviceDate?: ServiceDate;
  readonly headsign?: string;
}

export type WalkFeatures = Partial<Omit<PathFeatures, 'geometry'>> & {
  readonly geometry?: PathFeatures['geometry'];
};

export interface BuiltNetwork {
  readonly snapshot: TimetableSnapshot;
  readonly stations: ReadonlyMap<string, StationArtefact>;
  /** Look-ups for writing readable assertions. */
  platformIdx(station: string, code: string | null): number;
  tripIdx(label: string): number;
  time(hhmm: string, serviceDate?: ServiceDate): Epoch;
}

interface PendingTrip {
  readonly label: string;
  readonly stops: readonly DslStop[];
  readonly options: TripOptions;
}

interface PendingWalk {
  readonly station: string;
  readonly from: string | null;
  readonly to: string | null;
  readonly features: WalkFeatures;
}

export class NetworkBuilder {
  private readonly stationKeys: string[] = [];
  private readonly complexes: Complex[] = [];
  private readonly platforms: Platform[] = [];
  private readonly trips: PendingTrip[] = [];
  private readonly walks: PendingWalk[] = [];
  private readonly rules: {
    station: string;
    from: string | null;
    to: string | null;
    type: 0 | 1 | 2 | 3;
    minS: number | null;
    fromTrip: string | null;
    toTrip: string | null;
  }[] = [];

  constructor(
    private readonly serviceDate: ServiceDate = '20261211',
    private readonly utcOffsetH = 1,
  ) {}

  station(
    key: string,
    name: string,
    platformCodes: readonly (string | null)[],
    options: StationOptions = {},
  ): this {
    if (this.stationKeys.includes(key)) {
      throw new Error(`station '${key}' defined twice`);
    }
    const complexIdx = this.complexes.length;
    this.stationKeys.push(key);
    this.complexes.push({
      id: `stoparea:${key}`,
      name,
      lat: options.lat ?? 52 + complexIdx * 0.01,
      lon: options.lon ?? 5,
      iffCode: options.iffCode ?? key,
      standardChangeS: options.standardChangeS ?? null,
    });
    for (const code of platformCodes) {
      this.platforms.push({
        id: platformId(key, code),
        complexIdx,
        code,
        mode: options.mode ?? (code === null ? 'metro' : 'rail'),
        lat: options.lat ?? 52 + complexIdx * 0.01,
        lon: options.lon ?? 5,
      });
    }
    return this;
  }

  /** A trip. The label's last number becomes the train number ('IC 3567' -> '3567'). */
  trip(label: string, stops: readonly DslStop[], options: TripOptions = {}): this {
    if (stops.length < 2) {
      throw new Error(`trip '${label}' needs at least 2 stops`);
    }
    if (this.trips.some((t) => t.label === label)) {
      throw new Error(`trip '${label}' defined twice`);
    }
    this.trips.push({ label, stops, options });
    return this;
  }

  /** A walking path between two platforms of one station (one direction). */
  walk(station: string, from: string | null, to: string | null, features: WalkFeatures): this {
    this.walks.push({ station, from, to, features });
    return this;
  }

  /** An official change rule (as in GTFS transfers.txt). */
  rule(
    station: string,
    from: string | null,
    to: string | null,
    type: 0 | 1 | 2 | 3,
    options: { minS?: number; fromTrip?: string; toTrip?: string } = {},
  ): this {
    this.rules.push({
      station,
      from,
      to,
      type,
      minS: options.minS ?? null,
      fromTrip: options.fromTrip ?? null,
      toTrip: options.toTrip ?? null,
    });
    return this;
  }

  build(): BuiltNetwork {
    const pIdx = (station: string, code: string | null): number => {
      const idx = this.platforms.findIndex((p) => p.id === platformId(station, code));
      if (idx === -1) {
        throw new Error(`unknown platform '${platformId(station, code)}'`);
      }
      return idx;
    };
    const time = (hhmm: string, date: ServiceDate = this.serviceDate): Epoch =>
      serviceDayOrigin(date, this.utcOffsetH) + gtfsSeconds(hhmm);

    const routes: Route[] = [];
    const trips: Trip[] = [];
    const cols = {
      tripIdx: [] as number[],
      seq: [] as number[],
      platformIdx: [] as number[],
      arrival: [] as number[],
      departure: [] as number[],
      pickup: [] as number[],
      dropOff: [] as number[],
    };
    this.trips.forEach((pending, tIdx) => {
      const date = pending.options.serviceDate ?? this.serviceDate;
      const firstPlatform = pIdx(pending.stops[0]?.[0] ?? '', pending.stops[0]?.[1] ?? null);
      const mode = pending.options.mode ?? this.platforms[firstPlatform]?.mode ?? 'rail';
      const product = pending.label.split(/\s+/)[0] ?? pending.label;
      let routeIdx = routes.findIndex((r) => r.shortName === product && r.mode === mode);
      if (routeIdx === -1) {
        routeIdx = routes.length;
        routes.push({
          id: `R_${product}_${mode}`,
          agencyId: null,
          shortName: product,
          longName: null,
          mode,
        });
      }
      const trainNumber = /(\d+)\s*$/.exec(pending.label)?.[1] ?? null;
      trips.push({
        id: `${pending.label}@${date}`,
        gtfsTripId: pending.label,
        routeIdx,
        serviceDate: date,
        trainNumber: mode === 'rail' ? trainNumber : null,
        realtimeTripId: null,
        headsign: pending.options.headsign ?? null,
        product,
        firstEvent: cols.tripIdx.length,
        eventCount: pending.stops.length,
      });
      let previous = -Infinity;
      pending.stops.forEach((stop, i) => {
        const arrival = time(stop[2], date);
        const departure = stop.length === 4 ? time(stop[3], date) : arrival;
        if (departure < arrival || arrival < previous) {
          throw new Error(`trip '${pending.label}': times go backwards at stop ${i + 1}`);
        }
        previous = departure;
        cols.tripIdx.push(tIdx);
        cols.seq.push(i + 1);
        cols.platformIdx.push(pIdx(stop[0], stop[1]));
        cols.arrival.push(arrival);
        cols.departure.push(departure);
        cols.pickup.push(i === pending.stops.length - 1 ? 1 : 0);
        cols.dropOff.push(i === 0 ? 1 : 0);
      });
    });
    const events: StopEvents = {
      length: cols.tripIdx.length,
      tripIdx: Int32Array.from(cols.tripIdx),
      seq: Int32Array.from(cols.seq),
      platformIdx: Int32Array.from(cols.platformIdx),
      arrival: Uint32Array.from(cols.arrival),
      departure: Uint32Array.from(cols.departure),
      pickup: Uint8Array.from(cols.pickup),
      dropOff: Uint8Array.from(cols.dropOff),
    };
    const tripIdx = (label: string): number => {
      const idx = this.trips.findIndex((t) => t.label === label);
      if (idx === -1) {
        throw new Error(`unknown trip '${label}'`);
      }
      return idx;
    };
    const changeRules: ChangeRule[] = this.rules.map((r) => ({
      fromPlatformIdx: pIdx(r.station, r.from),
      toPlatformIdx: pIdx(r.station, r.to),
      fromTripIdx: r.fromTrip === null ? null : tripIdx(r.fromTrip),
      toTripIdx: r.toTrip === null ? null : tripIdx(r.toTrip),
      transferType: r.type,
      minTransferTimeS: r.minS,
    }));

    const allTimes = [...cols.arrival, ...cols.departure];
    const snapshot: TimetableSnapshot = {
      id: 'dsl',
      serviceDates: [...new Set(trips.map((t) => t.serviceDate))].sort(),
      validFrom: allTimes.length > 0 ? Math.min(...allTimes) : 0,
      validTo: allTimes.length > 0 ? Math.max(...allTimes) : 0,
      modes: TEST_MODE_CONFIG,
      complexes: this.complexes,
      platforms: this.platforms,
      routes,
      trips,
      events,
      changeRules,
    };
    return {
      snapshot,
      stations: this.buildStations(pIdx),
      platformIdx: pIdx,
      tripIdx,
      time,
    };
  }

  private buildStations(
    pIdx: (station: string, code: string | null) => number,
  ): Map<string, StationArtefact> {
    const result = new Map<string, StationArtefact>();
    for (const key of this.stationKeys) {
      const complexIdx = this.stationKeys.indexOf(key);
      const complex = this.complexes[complexIdx];
      const walks = this.walks.filter((w) => w.station === key);
      if (complex === undefined || walks.length === 0) {
        continue;
      }
      const platforms = this.platforms.filter((p) => p.complexIdx === complexIdx);
      result.set(complex.id, {
        format_version: 1,
        complex_id: complex.id,
        name: complex.name,
        coverage: 'heuristic',
        osm_timestamp: null,
        source_sha256: null,
        builder_version: 'dsl',
        on_platform_default_m: 20,
        platforms: platforms.map((p) => ({
          platform_id: p.id,
          code: p.code,
          mode: p.mode,
          length_m: null,
          access_points: [],
        })),
        pairs: walks.map((w) => {
          const from = this.platforms[pIdx(key, w.from)];
          const to = this.platforms[pIdx(key, w.to)];
          return {
            from_platform_id: from?.id ?? '',
            to_platform_id: to?.id ?? '',
            paths: [
              {
                horizontal_m: w.features.horizontal_m ?? 0,
                stairs_up_rise_m: w.features.stairs_up_rise_m ?? 0,
                stairs_down_rise_m: w.features.stairs_down_rise_m ?? 0,
                escalators: w.features.escalators ?? [],
                lifts: w.features.lifts ?? 0,
                safety_flags: w.features.safety_flags ?? [],
                geometry: w.features.geometry ?? 'heuristic',
                segments: w.features.segments ?? [],
              },
            ],
          };
        }),
        unmapped_platforms: [],
        notes: [],
      });
    }
    return result;
  }
}

function platformId(station: string, code: string | null): string {
  return `${station}-${code ?? 'm'}`;
}

/** Start describing a network. Defaults: service date 20261211, UTC+1. */
export function network(serviceDate: ServiceDate = '20261211', utcOffsetH = 1): NetworkBuilder {
  return new NetworkBuilder(serviceDate, utcOffsetH);
}
