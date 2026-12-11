/**
 * Build the name lookup for a search result: only the stations, platforms and trips the
 * itineraries actually mention (a full snapshot has tens of thousands of trips; the UI needs a
 * handful). Shared by the FakeEngine and the real-engine adapter.
 */
import type {
  Itinerary,
  Mode,
  PlatformState,
  SearchResult,
  TimetableSnapshot,
} from '@sprinter/engine';
import type { ComplexInfo, PlatformInfo, SearchLookup, StationOption, TripInfo } from './api.ts';

export function buildLookup(snapshot: TimetableSnapshot, result: SearchResult): SearchLookup {
  const complexes: Record<number, ComplexInfo> = {};
  const platforms: Record<number, PlatformInfo> = {};
  const trips: Record<number, TripInfo> = {};

  const addComplex = (idx: number): void => {
    const c = snapshot.complexes[idx];
    if (c !== undefined) {
      complexes[idx] = { id: c.id, name: c.name, iffCode: c.iffCode };
    }
  };
  const addPlatform = (idx: number | null): void => {
    if (idx === null) {
      return;
    }
    const p = snapshot.platforms[idx];
    if (p !== undefined) {
      platforms[idx] = { id: p.id, code: p.code, mode: p.mode, complexIdx: p.complexIdx };
      addComplex(p.complexIdx);
    }
  };
  const addPlatformState = (state: PlatformState): void => {
    addPlatform(state.plannedIdx);
    addPlatform(state.actualIdx);
  };
  const addTrip = (idx: number): void => {
    const t = snapshot.trips[idx];
    if (t === undefined) {
      return;
    }
    const route = snapshot.routes[t.routeIdx];
    trips[idx] = {
      id: t.id,
      trainNumber: t.trainNumber,
      product: t.product,
      headsign: t.headsign,
      mode: route?.mode ?? 'rail',
      serviceDate: t.serviceDate,
    };
  };
  const addItinerary = (it: Itinerary): void => {
    for (const leg of it.legs) {
      addPlatformState(leg.from);
      addPlatformState(leg.to);
      if (leg.kind === 'ride') {
        addTrip(leg.tripIdx);
      } else {
        addComplex(leg.complexIdx);
        addTrip(leg.inboundTripIdx);
        addTrip(leg.onwardTripIdx);
      }
    }
  };
  result.baseline.forEach(addItinerary);
  result.aggressive.forEach(addItinerary);
  return { complexes, platforms, trips };
}

/** Station picker entries: every complex of the snapshot, sorted by name (Dutch collation). */
export function stationOptions(snapshot: TimetableSnapshot): StationOption[] {
  const collator = new Intl.Collator('nl', { sensitivity: 'base' });
  return snapshot.complexes
    .map((c) => ({ id: c.id, name: c.name, code: c.iffCode }))
    .sort((a, b) => collator.compare(a.name, b.name));
}

/** Door-close lead per enabled mode, from the snapshot's ModeConfig. */
export function doorCloseLeads(snapshot: TimetableSnapshot): Partial<Record<Mode, number>> {
  const leads: Partial<Record<Mode, number>> = {};
  for (const m of snapshot.modes.modes) {
    if (m.enabled) {
      leads[m.mode] = m.door_close_lead_s;
    }
  }
  return leads;
}
