/**
 * Decode a timetable snapshot (manifest + Arrow IPC bytes) into the engine's TimetableSnapshot.
 *
 * Pure: bytes in, objects out. Fetching, caching and hash checks happen in the caller (app or
 * verify harness). Every table's columns are checked against the contract generated from the
 * Python side (`SNAPSHOT_TABLES`) before anything is read: a mismatch is an error, never a
 * silent misread.
 */
import { DataType, Precision, tableFromIPC, type Table, type Vector } from 'apache-arrow';
import { SNAPSHOT_TABLES, type Mode, type SnapshotManifest } from '@sprinter/contracts';
import type {
  ChangeRule,
  Complex,
  Platform,
  Route,
  StopEvents,
  TimetableSnapshot,
  Trip,
} from '../contracts.ts';

export class SnapshotFormatError extends Error {
  override name = 'SnapshotFormatError';
}

type TableSpec = (typeof SNAPSHOT_TABLES)[number];
type TableName = TableSpec['name'];
type ColumnType = TableSpec['columns'][number]['type'];

const MODES: readonly Mode[] = ['rail', 'metro', 'tram', 'bus', 'ferry'];

function typeMatches(expected: ColumnType, actual: DataType): boolean {
  switch (expected) {
    case 'utf8':
      return DataType.isUtf8(actual);
    case 'int32':
      return DataType.isInt(actual) && actual.bitWidth === 32 && actual.isSigned;
    case 'uint32':
      return DataType.isInt(actual) && actual.bitWidth === 32 && !actual.isSigned;
    case 'uint8':
      return DataType.isInt(actual) && actual.bitWidth === 8 && !actual.isSigned;
    case 'float64':
      return DataType.isFloat(actual) && actual.precision === Precision.DOUBLE;
  }
}

export function checkTable(spec: TableSpec, table: Table): void {
  const fields = table.schema.fields;
  if (fields.length !== spec.columns.length) {
    throw new SnapshotFormatError(
      `${spec.name}: expected ${spec.columns.length} columns, found ${fields.length}`,
    );
  }
  spec.columns.forEach((col, i) => {
    const field = fields[i];
    if (field?.name !== col.name) {
      throw new SnapshotFormatError(`${spec.name}: column ${i} should be '${col.name}'`);
    }
    if (!typeMatches(col.type, field.type)) {
      throw new SnapshotFormatError(`${spec.name}.${col.name}: expected ${col.type}`);
    }
    if (field.nullable !== col.nullable) {
      throw new SnapshotFormatError(`${spec.name}.${col.name}: nullability differs from contract`);
    }
    /* v8 ignore next 3 -- only reachable with a writer that violates the Arrow spec */
    if (!col.nullable && child(table, col.name).nullCount > 0) {
      throw new SnapshotFormatError(`${spec.name}.${col.name}: nulls in a non-nullable column`);
    }
  });
}

function child(table: Table, name: string): Vector {
  // checkTable has verified every column exists, so this lookup cannot fail.
  return table.getChild(name) as Vector;
}

/**
 * Element i of a column. All columns of one Arrow table have exactly numRows entries and the
 * loops below never exceed numRows, so `i` is always in range: no fallback value is needed.
 */
function at<T>(column: ArrayLike<T>, i: number): T {
  return column[i] as T;
}

const int32 = (t: Table, n: string): Int32Array => Int32Array.from(child(t, n).toArray());
const uint32 = (t: Table, n: string): Uint32Array => Uint32Array.from(child(t, n).toArray());
const uint8 = (t: Table, n: string): Uint8Array => Uint8Array.from(child(t, n).toArray());
const float64 = (t: Table, n: string): Float64Array => Float64Array.from(child(t, n).toArray());
const strings = (t: Table, n: string): (string | null)[] =>
  Array.from(child(t, n), (v) => (v === null ? null : String(v)));
// Non-nullable columns were checked by checkTable, so they contain no nulls.
const required = (t: Table, n: string): string[] => strings(t, n) as string[];
const orNull = (v: number): number | null => (v === -1 ? null : v);

export function asMode(value: string, where: string): Mode {
  const mode = MODES.find((m) => m === value);
  if (mode === undefined) {
    throw new SnapshotFormatError(`${where}: unknown mode '${value}'`);
  }
  return mode;
}

export function asTransferType(value: number, row: number): 0 | 1 | 2 | 3 {
  if (value === 0 || value === 1 || value === 2 || value === 3) {
    return value;
  }
  throw new SnapshotFormatError(`change_rules row ${row}: transfer_type ${value} is not 0-3`);
}

/**
 * GTFS pickup and drop-off types are 0-3: the timetable groups trips into patterns by a key that
 * holds both types of a stop in one character, which needs that range.
 */
export function checkStopTypes(values: Uint8Array, column: 'pickup' | 'drop_off'): void {
  const row = values.findIndex((v) => v > 3);
  if (row !== -1) {
    throw new SnapshotFormatError(
      `stop_events row ${row}: ${column} ${String(at(values, row))} is not 0-3`,
    );
  }
}

/** Every stop event belongs to exactly one trip (the engine relies on this grouping). */
export function checkEventCoverage(trips: readonly Trip[], eventCount: number): void {
  const covered = trips.reduce((sum, trip) => sum + trip.eventCount, 0);
  if (covered !== eventCount) {
    throw new SnapshotFormatError('trips do not cover stop_events exactly');
  }
}

/** Decode a snapshot. `files` maps the file names listed in the manifest to their bytes. */
export function decodeSnapshot(
  manifest: SnapshotManifest,
  files: Readonly<Record<string, Uint8Array>>,
): TimetableSnapshot {
  if (manifest.format_version !== 1) {
    throw new SnapshotFormatError(`unsupported snapshot format ${String(manifest.format_version)}`);
  }
  const tables = new Map<TableName, Table>();
  for (const spec of SNAPSHOT_TABLES) {
    const entry = manifest.files.find((f) => f.table === spec.name);
    const bytes = entry === undefined ? undefined : files[entry.file];
    if (entry === undefined || bytes === undefined) {
      throw new SnapshotFormatError(`snapshot is missing table '${spec.name}'`);
    }
    const table = tableFromIPC(bytes);
    checkTable(spec, table);
    if (table.numRows !== entry.rows) {
      throw new SnapshotFormatError(`${spec.name}: manifest says ${entry.rows} rows`);
    }
    tables.set(spec.name, table);
  }
  const get = (name: TableName): Table => tables.get(name) as Table;

  const c = get('complexes');
  const cIds = required(c, 'complex_id');
  const cNames = required(c, 'name');
  const cLat = float64(c, 'lat');
  const cLon = float64(c, 'lon');
  const cIff = strings(c, 'iff_code');
  const cChange = int32(c, 'standard_change_s');
  const complexes: Complex[] = cIds.map((id, i) => ({
    id,
    name: at(cNames, i),
    lat: at(cLat, i),
    lon: at(cLon, i),
    iffCode: at(cIff, i),
    standardChangeS: orNull(at(cChange, i)),
  }));

  const p = get('platforms');
  const pIds = required(p, 'platform_id');
  const pComplex = int32(p, 'complex_idx');
  const pCode = strings(p, 'code');
  const pMode = required(p, 'mode');
  const pLat = float64(p, 'lat');
  const pLon = float64(p, 'lon');
  const platforms: Platform[] = pIds.map((id, i) => ({
    id,
    complexIdx: at(pComplex, i),
    code: at(pCode, i),
    mode: asMode(at(pMode, i), `platforms row ${i}`),
    lat: at(pLat, i),
    lon: at(pLon, i),
  }));

  const r = get('routes');
  const rIds = required(r, 'route_id');
  const rAgency = strings(r, 'agency_id');
  const rShort = strings(r, 'short_name');
  const rLong = strings(r, 'long_name');
  const rMode = required(r, 'mode');
  const routes: Route[] = rIds.map((id, i) => ({
    id,
    agencyId: at(rAgency, i),
    shortName: at(rShort, i),
    longName: at(rLong, i),
    mode: asMode(at(rMode, i), `routes row ${i}`),
  }));

  const t = get('trips');
  const tIds = required(t, 'trip_id');
  const tGtfs = required(t, 'gtfs_trip_id');
  const tRoute = int32(t, 'route_idx');
  const tDate = required(t, 'service_date');
  const tTrain = strings(t, 'train_number');
  const tRt = strings(t, 'realtime_trip_id');
  const tHead = strings(t, 'headsign');
  const tProduct = strings(t, 'product');
  const tFirst = int32(t, 'first_event');
  const tCount = int32(t, 'event_count');
  const trips: Trip[] = tIds.map((id, i) => ({
    id,
    gtfsTripId: at(tGtfs, i),
    routeIdx: at(tRoute, i),
    serviceDate: at(tDate, i),
    trainNumber: at(tTrain, i),
    realtimeTripId: at(tRt, i),
    headsign: at(tHead, i),
    product: at(tProduct, i),
    firstEvent: at(tFirst, i),
    eventCount: at(tCount, i),
  }));

  const e = get('stop_events');
  const events: StopEvents = {
    length: e.numRows,
    tripIdx: int32(e, 'trip_idx'),
    seq: int32(e, 'seq'),
    platformIdx: int32(e, 'platform_idx'),
    arrival: uint32(e, 'arrival'),
    departure: uint32(e, 'departure'),
    pickup: uint8(e, 'pickup'),
    dropOff: uint8(e, 'drop_off'),
  };
  checkStopTypes(events.pickup, 'pickup');
  checkStopTypes(events.dropOff, 'drop_off');
  checkEventCoverage(trips, events.length);

  const k = get('change_rules');
  const kFrom = int32(k, 'from_platform_idx');
  const kTo = int32(k, 'to_platform_idx');
  const kFromTrip = int32(k, 'from_trip_idx');
  const kToTrip = int32(k, 'to_trip_idx');
  const kType = uint8(k, 'transfer_type');
  const kMin = int32(k, 'min_transfer_time_s');
  const changeRules: ChangeRule[] = Array.from(kFrom, (from, i) => ({
    fromPlatformIdx: from,
    toPlatformIdx: at(kTo, i),
    fromTripIdx: orNull(at(kFromTrip, i)),
    toTripIdx: orNull(at(kToTrip, i)),
    transferType: asTransferType(at(kType, i), i),
    minTransferTimeS: orNull(at(kMin, i)),
  }));

  return {
    id: manifest.snapshot_id,
    serviceDates: manifest.service_dates,
    validFrom: manifest.valid_from,
    validTo: manifest.valid_to,
    modes: manifest.modes,
    complexes,
    platforms,
    routes,
    trips,
    events,
    changeRules,
  };
}
