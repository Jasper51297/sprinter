/**
 * FakeEngine: DEMO DATA ONLY. Not a timetable, not a routing engine.
 *
 * Until the real McRAPTOR engine lands, this stands in for it so every screen can be built and
 * tested. It builds a tiny invented network with the engine's own test DSL
 * (`@sprinter/engine/testing`) around your chosen stations and returns realistic `Itinerary`
 * objects in the frozen contract shape:
 *
 * - four official-style (baseline) options, one of them a direct train;
 * - four tight options (bets), changing at a hub station (Utrecht, Rotterdam or Amsterdam):
 *     1. a cross-platform change with known risk; missing it costs nothing (a free bet);
 *     2. a change through a tunnel (stairs + escalator, crowded and narrow-platform flags);
 *     3. a change with no station map (heuristic geometry), so its risk is UNKNOWN;
 *     4. the tunnel change again, where missing it costs 22 minutes (not a free bet).
 *
 * The walking times follow docs/transfer-model.md with your profile, so switching profile
 * changes slack and hides options you can't make. Delay risk is a made-up normal spread, not the
 * Rijden de Treinen model. The UI shows a "demo data" banner whenever this engine answers.
 */
import type {
  Epoch,
  Fallback,
  Itinerary,
  MobilityProfile,
  Mode,
  PathFeatures,
  Query,
  RideLeg,
  Risk,
  SearchResult,
  Seconds,
  SlackBand,
  TimetableSnapshot,
  TransferEstimate,
  TransferLeg,
} from '@sprinter/engine';
import { network, type BuiltNetwork, type WalkFeatures } from '@sprinter/engine/testing';
import { amsterdamDate, amsterdamOffsetS, amsterdamParts } from '../domain/time.ts';
import type {
  AppEngine,
  DataStatus,
  RealtimeStatus,
  ReestimateRequest,
  SearchView,
} from './api.ts';
import { buildLookup, doorCloseLeads, stationOptions } from './lookup.ts';

interface DemoStation {
  readonly key: string;
  readonly name: string;
  /** Rail platform codes; null is a metro stop. Hubs list h0..h5 first. */
  readonly codes: readonly (string | null)[];
}

/** Invented platform layouts. Real station names, so the demo reads naturally. */
export const DEMO_STATIONS: readonly DemoStation[] = [
  { key: 'asd', name: 'Amsterdam Centraal', codes: ['10b', '11b', '2a', '5b', '7a', '13a', null] },
  { key: 'asdz', name: 'Amsterdam Zuid', codes: ['1', '2', '3', '4'] },
  { key: 'ah', name: 'Arnhem Centraal', codes: ['1', '2', '3'] },
  { key: 'gvc', name: 'Den Haag Centraal', codes: ['1', '4', '11', null] },
  { key: 'ehv', name: 'Eindhoven Centraal', codes: ['1', '2', '3', '6'] },
  { key: 'ledn', name: 'Leiden Centraal', codes: ['5', '8', '9'] },
  { key: 'rtb', name: 'Rotterdam Blaak', codes: ['1', '2'] },
  { key: 'rtd', name: 'Rotterdam Centraal', codes: ['11', '12', '4', '7', '9', '16', null] },
  { key: 'sdm', name: 'Schiedam Centrum', codes: ['1', '2', '3', '4'] },
  { key: 'shl', name: 'Schiphol Airport', codes: ['1-2', '3-4', '5-6'] },
  { key: 'ut', name: 'Utrecht Centraal', codes: ['18', '19', '5a', '11a', '12', '7'] },
  { key: 'zl', name: 'Zwolle', codes: ['1', '3', '8'] },
];

const HUBS = ['ut', 'rtd', 'asd'] as const;
/** Demo stand-in for NS's per-station standard change time at the hubs. */
export const DEMO_STANDARD_CHANGE_S = 240;
/** Made-up spread of inbound arrival delays (standard deviation, seconds). */
const DEMO_DELAY_SD_S = 45;
/** docs/transfer-model.md constants. */
const ESCALATOR_BELT_MPS = 0.5;
const ESCALATOR_ENTRY_S = 3;
const LIFT_COST_S = 90;
const ON_PLATFORM_M = 20;
/** Rail ↔ metro ticket gates (decision M7). */
const GATE_S = 10;

const DEMO_ASSUMPTION = 'Demo data: invented platforms, walking paths and delays (FakeEngine).';
const BEST_DOOR = 'Assumes you are at the best door: train position is not known yet.';

// Trains of the demo scenario. Times are minutes after your departure time.
const T = {
  I1: 'IC 2811',
  I2: 'SPR 6913',
  I3: 'IC 2815',
  I4: 'SPR 6917',
  O1: 'IC 3511',
  O2: 'IC 3513',
  O3: 'IC 3515',
  O4: 'IC 3517',
  O5: 'IC 3519',
  D1: 'IC 1741',
} as const;

const BASELINE_PLANS: readonly (readonly string[])[] = [
  [T.I1, T.O2],
  [T.I2, T.O3],
  [T.I3, T.O4],
  [T.D1],
];

const AGGRESSIVE_PLANS: readonly { readonly legs: readonly [string, string]; fallback: string }[] =
  [
    { legs: [T.I1, T.O1], fallback: T.O2 },
    { legs: [T.I2, T.O2], fallback: T.O3 },
    { legs: [T.I3, T.O3], fallback: T.O4 },
    { legs: [T.I4, T.O4], fallback: T.O5 },
  ];

function hubWalks(
  key: string,
  codes: readonly (string | null)[],
): [string, string, WalkFeatures][] {
  const [h0, h1, h2, h3] = codes;
  if (h0 == null || h1 == null || h2 == null || h3 == null) {
    return [];
  }
  return [
    [
      h0,
      h1,
      {
        horizontal_m: 12,
        geometry: 'osm',
        segments: [
          {
            kind: 'platform',
            label: `Across the island platform ${h0}/${h1}`,
            length_m: 12,
            rise_m: 0,
            safety_flags: [],
          },
        ],
      },
    ],
    [
      h3,
      h2,
      {
        horizontal_m: 60,
        stairs_down_rise_m: 4,
        escalators: [{ direction: 'up', length_m: 12, rise_m: 4 }],
        safety_flags: ['crowded', 'narrow_platform'],
        geometry: 'osm',
        segments: [
          {
            kind: 'platform',
            label: `Along platform ${h3} to the stairs`,
            length_m: 25,
            rise_m: 0,
            safety_flags: ['narrow_platform'],
          },
          {
            kind: 'stairs',
            label: `Stairs down to the passenger tunnel (${key})`,
            length_m: 8,
            rise_m: -4,
            safety_flags: ['crowded'],
          },
          {
            kind: 'walk',
            label: 'Passenger tunnel',
            length_m: 35,
            rise_m: 0,
            safety_flags: [],
          },
          {
            kind: 'escalator',
            label: `Escalator up to platform ${h2}`,
            length_m: 12,
            rise_m: 4,
            safety_flags: [],
          },
        ],
      },
    ],
  ];
}

function railCodes(station: DemoStation): string[] {
  return station.codes.filter((c): c is string => c !== null);
}

function hhmm(minutes: number): string {
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
}

interface Scenario {
  readonly from: DemoStation;
  readonly to: DemoStation;
  readonly hub: DemoStation;
  readonly serviceDate: string;
  readonly utcOffsetH: number;
  /** Minutes after local midnight of the first possible departure. */
  readonly startMin: number;
}

function buildNetwork(scenario: Scenario | null): BuiltNetwork {
  const date = scenario?.serviceDate ?? '20261211';
  const b = network(date, scenario?.utcOffsetH ?? 1);
  for (const s of DEMO_STATIONS) {
    const isHub = (HUBS as readonly string[]).includes(s.key);
    b.station(
      s.key,
      s.name,
      s.codes,
      isHub ? { iffCode: s.key, standardChangeS: DEMO_STANDARD_CHANGE_S } : { iffCode: s.key },
    );
    if (isHub) {
      for (const [from, to, features] of hubWalks(s.key, s.codes)) {
        b.walk(s.key, from, to, features);
      }
    }
  }
  if (scenario === null) {
    return b.build();
  }
  const { from, to, hub, startMin } = scenario;
  const [f0 = '', f1 = f0] = railCodes(from);
  const [t0 = '', t1 = t0] = railCodes(to);
  const [h0 = '', h1 = '', h2 = '', h3 = '', , h5 = ''] = railCodes(hub);
  const at = (min: number): string => hhmm(startMin + min);
  const F = from.key;
  const H = hub.key;
  const D = to.key;
  return b
    .trip(
      T.I1,
      [
        [F, f0, at(4)],
        [H, h0, at(26)],
      ],
      { headsign: hub.name },
    )
    .trip(
      T.I2,
      [
        [F, f1, at(9)],
        [H, h3, at(33)],
      ],
      { headsign: hub.name },
    )
    .trip(
      T.I3,
      [
        [F, f0, at(19)],
        [H, h0, at(41)],
      ],
      { headsign: hub.name },
    )
    .trip(
      T.I4,
      [
        [F, f1, at(34)],
        [H, h3, at(56)],
      ],
      { headsign: hub.name },
    )
    .trip(
      T.O1,
      [
        [H, h1, at(28)],
        [D, t0, at(55)],
      ],
      { headsign: to.name },
    )
    .trip(
      T.O2,
      [
        [H, h2, at(35)],
        [D, t0, at(64)],
      ],
      { headsign: to.name },
    )
    .trip(
      T.O3,
      [
        [H, h5, at(44)],
        [D, t1, at(71)],
      ],
      { headsign: to.name },
    )
    .trip(
      T.O4,
      [
        [H, h2, at(58)],
        [D, t0, at(85)],
      ],
      { headsign: to.name },
    )
    .trip(
      T.O5,
      [
        [H, h2, at(88)],
        [D, t0, at(115)],
      ],
      { headsign: to.name },
    )
    .trip(
      T.D1,
      [
        [F, f0, at(40)],
        [D, t1, at(93)],
      ],
      { headsign: to.name },
    )
    .build();
}

// ---------------------------------------------------------------------------------------------
// Transfer maths (docs/transfer-model.md), simplified for the demo
// ---------------------------------------------------------------------------------------------

function round1(x: number): number {
  return Math.round(x * 10) / 10;
}

function heuristicPath(sameBase: boolean, crossMode: boolean): PathFeatures {
  return {
    horizontal_m: sameBase ? 10 : crossMode ? 200 : 150,
    stairs_up_rise_m: sameBase ? 0 : crossMode ? 8 : 6,
    stairs_down_rise_m: sameBase ? 0 : crossMode ? 8 : 6,
    escalators: [],
    lifts: 0,
    safety_flags: [],
    geometry: 'heuristic',
    segments: [],
  };
}

function baseNumber(code: string | null): string | null {
  return code === null ? null : (/^\d+/.exec(code)?.[0] ?? code);
}

/** The mapped path between two platforms, or the heuristic fallback when there is no map. */
function pathBetween(net: BuiltNetwork, fromIdx: number, toIdx: number): PathFeatures {
  const { platforms, complexes } = net.snapshot;
  const from = platforms[fromIdx];
  const to = platforms[toIdx];
  const complex = from === undefined ? undefined : complexes[from.complexIdx];
  const pair = net.stations
    .get(complex?.id ?? '')
    ?.pairs.find((p) => p.from_platform_id === from?.id && p.to_platform_id === to?.id);
  if (pair !== undefined) {
    return pair.paths[0];
  }
  const sameBase = from?.code != null && baseNumber(from.code) === baseNumber(to?.code ?? null);
  return heuristicPath(sameBase, from?.mode !== to?.mode);
}

function doorLeadFor(snapshot: TimetableSnapshot, mode: Mode): Seconds {
  return snapshot.modes.modes.find((m) => m.mode === mode)?.door_close_lead_s ?? 20;
}

/**
 * Your personal t_needed for a path (pass 2). The operator's door-close lead counts only when the
 * profile respects the whistle (decision M11); `gatesS` is 10 between train and metro (M7).
 */
export function personalEstimate(
  profile: MobilityProfile,
  path: PathFeatures,
  doorLeadS: Seconds,
  extraAssumptions: readonly string[] = [],
  gatesS: Seconds = 0,
): TransferEstimate {
  const escalatorSpeed = profile.escalator.mode === 'stand' ? 0 : profile.escalator.addedSpeedMps;
  const escalators = path.escalators.reduce(
    (sum, e) => sum + ESCALATOR_ENTRY_S + e.length_m / (ESCALATOR_BELT_MPS + escalatorSpeed),
    0,
  );
  const breakdown = {
    alight: round1(profile.alightS),
    onPlatform: round1(ON_PLATFORM_M / profile.flatPaceMps),
    horizontal: round1(path.horizontal_m / profile.flatPaceMps),
    vertical: round1(
      path.stairs_up_rise_m / profile.stairUpMps +
        path.stairs_down_rise_m / profile.stairDownMps +
        escalators +
        path.lifts * LIFT_COST_S,
    ),
    gates: gatesS,
    doorLead: profile.respectDoorCloseLead === true ? doorLeadS : 0,
    reserve: profile.personalReserveS,
    calibration: 0,
  };
  const seconds = round1(Object.values(breakdown).reduce((a, b) => a + b, 0));
  const heuristic = path.geometry === 'heuristic';
  return {
    seconds,
    sigmaS: heuristic ? 30 : 10,
    breakdown,
    path,
    geometry: path.geometry,
    assumptions: [
      BEST_DOOR,
      ...(heuristic ? ['Estimated geometry: no station map for this platform pair.'] : []),
      ...extraAssumptions,
      DEMO_ASSUMPTION,
    ],
    safetyFlags: path.safety_flags,
  };
}

/** NS-style change time (pass 1): the whole value sits in `reserve`. */
function conservativeEstimate(path: PathFeatures): TransferEstimate {
  return {
    seconds: DEMO_STANDARD_CHANGE_S,
    sigmaS: 0,
    breakdown: {
      alight: 0,
      onPlatform: 0,
      horizontal: 0,
      vertical: 0,
      gates: 0,
      doorLead: 0,
      reserve: DEMO_STANDARD_CHANGE_S,
      calibration: 0,
    },
    path,
    geometry: path.geometry,
    assumptions: ['Official NS-style change time for this station (demo value: 4 min).'],
    safetyFlags: path.safety_flags,
  };
}

/** Standard normal CDF (Abramowitz & Stegun 7.1.26; error < 1.5e-7). */
export function normalCdf(z: number): number {
  const x = Math.abs(z) / Math.SQRT2;
  const t = 1 / (1 + 0.3275911 * x);
  const poly =
    t *
    (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))));
  const erf = 1 - poly * Math.exp(-x * x);
  return z >= 0 ? 0.5 * (1 + erf) : 0.5 * (1 - erf);
}

function demoRisk(slackS: Seconds, needed: TransferEstimate): Risk {
  if (needed.geometry === 'heuristic') {
    return {
      pMake: null,
      band: 'unknown',
      drivers: [
        {
          kind: 'heuristic-geometry',
          detail: 'No station map for this platform pair and no logged outcomes yet.',
        },
        { kind: 'platform-not-confirmed', detail: 'Planned platforms; not confirmed live.' },
      ],
    };
  }
  const sd = Math.sqrt(needed.sigmaS ** 2 + 300 + DEMO_DELAY_SD_S ** 2);
  const pMake = Math.min(0.99, Math.max(0.01, Math.round(normalCdf(slackS / sd) * 100) / 100));
  return {
    pMake,
    band: pMake >= 0.9 ? 'high' : pMake >= 0.7 ? 'medium' : 'low',
    drivers: [
      {
        kind: 'inbound-delay',
        detail: `Demo: invented arrival-delay spread (σ ${DEMO_DELAY_SD_S} s) for the inbound train.`,
      },
      { kind: 'model-uncertainty', detail: `Walking-time estimate ±${needed.sigmaS} s.` },
      { kind: 'platform-not-confirmed', detail: 'Planned platforms; not confirmed live.' },
    ],
  };
}

export function slackBand(slackS: Seconds): SlackBand {
  return slackS >= 120 ? 0 : slackS >= 60 ? 1 : slackS >= 30 ? 2 : 3;
}

// ---------------------------------------------------------------------------------------------
// Itineraries
// ---------------------------------------------------------------------------------------------

function ride(net: BuiltNetwork, label: string): RideLeg {
  const tripIdx = net.tripIdx(label);
  const { trips, events, routes } = net.snapshot;
  const trip = trips[tripIdx];
  if (trip === undefined) {
    throw new Error(`demo trip ${label} missing`);
  }
  const first = trip.firstEvent;
  const last = trip.firstEvent + trip.eventCount - 1;
  return {
    kind: 'ride',
    tripIdx,
    tripId: trip.id,
    trainNumber: trip.trainNumber,
    mode: routes[trip.routeIdx]?.mode ?? 'rail',
    from: { plannedIdx: events.platformIdx[first] ?? -1, actualIdx: null, confirmed: false },
    to: { plannedIdx: events.platformIdx[last] ?? -1, actualIdx: null, confirmed: false },
    departure: events.departure[first] ?? 0,
    arrival: events.arrival[last] ?? 0,
  };
}

function transfer(
  net: BuiltNetwork,
  inbound: RideLeg,
  onward: RideLeg,
  profile: MobilityProfile,
  kind: 'baseline' | 'aggressive',
  fallback: Fallback | null,
): TransferLeg {
  const path = pathBetween(net, inbound.to.plannedIdx, onward.from.plannedIdx);
  const doorLead = doorLeadFor(net.snapshot, onward.mode);
  const modes = new Set([inbound.mode, onward.mode]);
  const gates = modes.has('rail') && modes.has('metro') ? GATE_S : 0;
  const personal = personalEstimate(profile, path, doorLead, [], gates);
  const needed = kind === 'aggressive' ? personal : conservativeEstimate(path);
  const availableS = onward.departure - inbound.arrival;
  const slackS = round1(availableS - needed.seconds);
  const b = personal.breakdown;
  const budget =
    availableS - (b.alight + b.vertical + b.gates + b.doorLead + b.reserve + b.calibration);
  const risk = demoRisk(availableS - personal.seconds, personal);
  return {
    kind: 'transfer',
    complexIdx: net.snapshot.platforms[inbound.to.plannedIdx]?.complexIdx ?? -1,
    inboundTripIdx: inbound.tripIdx,
    onwardTripIdx: onward.tripIdx,
    from: inbound.to,
    to: onward.from,
    availableS,
    needed,
    conservativeNeededS: DEMO_STANDARD_CHANGE_S,
    slackS,
    requiredPaceMps: budget > 0 ? round1((ON_PLATFORM_M + path.horizontal_m) / budget) : null,
    tight: availableS < DEMO_STANDARD_CHANGE_S,
    // Decision M11: boarding after the whistle is offered only with this warning, and only
    // on tight changes (one that meets the official time is not an after-whistle change).
    risk:
      kind === 'aggressive' &&
      availableS < DEMO_STANDARD_CHANGE_S &&
      profile.respectDoorCloseLead !== true &&
      slackS < doorLead
        ? {
            ...risk,
            drivers: [
              {
                kind: 'boards-after-whistle',
                detail: `Boarding in the last ${doorLead} s before departure.`,
              },
              ...risk.drivers,
            ],
          }
        : risk,
    fallback,
    personalNeeded: personal,
  };
}

function itinerary(
  kind: 'baseline' | 'aggressive',
  legs: readonly (RideLeg | TransferLeg)[],
  savingS: Seconds | null,
  bet: Itinerary['bet'],
): Itinerary {
  const rides = legs.filter((l): l is RideLeg => l.kind === 'ride');
  const transfers = legs.filter((l): l is TransferLeg => l.kind === 'transfer');
  const worst = transfers.reduce((min, t) => Math.min(min, t.slackS), Infinity);
  return {
    kind,
    legs,
    departure: rides[0]?.departure ?? 0,
    arrival: rides[rides.length - 1]?.arrival ?? 0,
    transfers: transfers.length,
    worstSlackBand: transfers.length === 0 ? 0 : slackBand(worst),
    savingS,
    bet,
    label: kind === 'baseline' ? 'baseline' : 'sprinter-estimate',
  };
}

function demoSearch(net: BuiltNetwork, query: Query): SearchResult {
  const { profile } = query;
  const inWindow = (it: Itinerary): boolean =>
    it.departure >= query.departAfter && it.departure <= query.departAfter + query.windowS;

  const baseline = BASELINE_PLANS.filter((plan) => plan.length - 1 <= query.maxTransfers)
    .map((plan) => {
      const rides = plan.map((label) => ride(net, label));
      const legs: (RideLeg | TransferLeg)[] = [];
      rides.forEach((r, i) => {
        const prev = rides[i - 1];
        if (prev !== undefined) {
          legs.push(transfer(net, prev, r, profile, 'baseline', null));
        }
        legs.push(r);
      });
      return itinerary('baseline', legs, null, null);
    })
    .filter(inWindow)
    .sort((a, b) => a.departure - b.departure);

  const aggressive: Itinerary[] = [];
  if (query.maxTransfers >= 1) {
    for (const plan of AGGRESSIVE_PLANS) {
      const [inbound, onward] = plan.legs.map((label) => ride(net, label)) as [RideLeg, RideLeg];
      const fallbackRide = ride(net, plan.fallback);
      // "Best baseline departing no earlier" (docs/risk-model.md).
      const reference = baseline
        .filter((b) => b.departure >= inbound.departure)
        .reduce<Itinerary | null>(
          (best, b) => (best === null || b.arrival < best.arrival ? b : best),
          null,
        );
      const baselineArrival = reference?.arrival ?? null;
      const fallback: Fallback = {
        itinerary: {
          departure: fallbackRide.departure,
          arrival: fallbackRide.arrival,
          transfers: 0,
          trainNumbers: [fallbackRide.trainNumber],
        },
        arrival: fallbackRide.arrival,
        costVsPlanS: fallbackRide.arrival - onward.arrival,
        costVsBaselineS: baselineArrival === null ? null : fallbackRide.arrival - baselineArrival,
      };
      const leg = transfer(net, inbound, onward, profile, 'aggressive', fallback);
      if (leg.slackS < 0) {
        continue; // not physically possible with this profile
      }
      const p = leg.risk.pMake;
      const savingS = baselineArrival === null ? 0 : baselineArrival - onward.arrival;
      const costIfMissed = fallback.costVsBaselineS;
      const it = itinerary('aggressive', [inbound, leg, onward], savingS, {
        pMake: p,
        savingIfMadeS: savingS,
        costIfMissedVsBaselineS: costIfMissed,
        expectedSavingS:
          p === null || baselineArrival === null
            ? null
            : Math.round(baselineArrival - (p * onward.arrival + (1 - p) * fallbackRide.arrival)),
        freeBet: costIfMissed !== null && costIfMissed <= 0,
      });
      if (inWindow(it)) {
        aggressive.push(it);
      }
    }
  }
  return { baseline, aggressive, diagnostics: { runs: 0, rounds: 0, labels: 0 } };
}

function scenarioFor(query: Query): Scenario | null {
  const key = (id: string): string => id.replace(/^stoparea:/, '');
  const from = DEMO_STATIONS.find((s) => s.key === key(query.from));
  const to = DEMO_STATIONS.find((s) => s.key === key(query.to));
  if (from === undefined || to === undefined || from === to) {
    return null;
  }
  const hubKey = HUBS.find((h) => h !== from.key && h !== to.key);
  const hub = DEMO_STATIONS.find((s) => s.key === hubKey);
  if (hub === undefined) {
    return null;
  }
  const local = amsterdamParts(query.departAfter);
  const secondsOfDay = local.hour * 3600 + local.minute * 60 + local.second;
  return {
    from,
    to,
    hub,
    serviceDate: amsterdamDate(query.departAfter),
    utcOffsetH: amsterdamOffsetS(query.departAfter) / 3600,
    startMin: Math.ceil(secondsOfDay / 60),
  };
}

/** Demo data has no live delays: every demo search is on planned (invented) times. */
const DEMO_REALTIME: RealtimeStatus = { kind: 'planned', reason: 'demo' };

/** Create the demo engine. `builtAt` is shown as the (demo) data age. */
export function createFakeEngine(builtAt: Epoch): AppEngine {
  const stationsNet = buildNetwork(null);
  const status: DataStatus = {
    demo: true,
    snapshotId: 'demo-fake-engine',
    timetable: { source: 'demo', builtAt, validFrom: null, validTo: null, serviceDates: [] },
    stations: { source: 'demo', builtAt },
    delays: { source: 'demo', builtAt },
    doorCloseLeadS: doorCloseLeads(stationsNet.snapshot),
    attribution: ['Demo data generated by the app (FakeEngine): not a real timetable.'],
  };
  return {
    status: () => Promise.resolve(status),
    stations: () => Promise.resolve(stationOptions(stationsNet.snapshot)),
    search: (query: Query): Promise<SearchView> => {
      const scenario = scenarioFor(query);
      if (scenario === null) {
        const empty: SearchResult = {
          baseline: [],
          aggressive: [],
          diagnostics: { runs: 0, rounds: 0, labels: 0 },
        };
        return Promise.resolve({
          query,
          result: empty,
          lookup: buildLookup(stationsNet.snapshot, empty),
          realtime: DEMO_REALTIME,
        });
      }
      const net = buildNetwork(scenario);
      const result = demoSearch(net, query);
      return Promise.resolve({
        query,
        result,
        lookup: buildLookup(net.snapshot, result),
        realtime: DEMO_REALTIME,
      });
    },
    reestimate: (req: ReestimateRequest): Promise<TransferEstimate | null> => {
      const { platforms } = stationsNet.snapshot;
      const toIdx = platforms.findIndex(
        (p) =>
          p.complexIdx === req.complexIdx &&
          p.code !== null &&
          p.code.toLowerCase() === req.toPlatformCode.toLowerCase(),
      );
      const to = platforms[toIdx];
      if (to === undefined) {
        return Promise.resolve(null);
      }
      const path = pathBetween(stationsNet, req.fromPlatformIdx, toIdx);
      return Promise.resolve(
        personalEstimate(req.profile, path, doorLeadFor(stationsNet.snapshot, to.mode), [
          `Re-estimated for the newly assigned platform ${to.code ?? ''}.`,
        ]),
      );
    },
  };
}
