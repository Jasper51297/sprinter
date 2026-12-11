import { describe, expect, it } from 'vitest';
import type { ModeConfig, PathFeatures, StationArtefact } from '@sprinter/contracts';
import type {
  CalibrationState,
  MobilityProfile,
  TimetableSnapshot,
  TransferContext,
  TransferModel,
} from '../contracts.ts';
import { DEFAULT_PROFILES } from '../profiles.ts';
import { network, TEST_MODE_CONFIG } from '../testing/dsl.ts';
import { calibratedPairs, pairCalibration, pairOutcomes } from './calibration.ts';
import {
  ESCALATOR_BELT_MPS,
  ESCALATOR_ENTRY_S,
  GATE_S,
  HEURISTIC_ASSUMPTION,
  LIFT_COST_S,
} from './constants.ts';
import { baseNumber, distanceM, heuristicPath, samePhysicalPlatform } from './geometry.ts';
import { createTransferModels, neededSecondsOf } from './index.ts';
import { defaultChangeS, describeDefaultChange, doorLeadS, gatesS, tripMode } from './modes.ts';
import {
  TransferInputError,
  validateCalibration,
  validateModes,
  validateProfile,
} from './validate.ts';
import { PathCatalog, pathTimes } from './paths.ts';
import { ChangeRuleIndex, describeRule } from './rules.ts';

const running = DEFAULT_PROFILES.running;
/** Running, with the NS door-close lead respected (decision M11: off by default). */
const runningWithWhistle: MobilityProfile = { ...running, respectDoorCloseLead: true };

/**
 * Rotterdam-like station: rail 6 and 14 (74 m apart, as in the fixture), 5a/5b (one physical
 * platform), metro M (deep), and a second station to test "different complexes".
 */
function rotterdam() {
  const net = network()
    .station('rtd', 'Rotterdam Centraal', ['6', '14', '5a', '5b', null], { iffCode: 'rtd' })
    .station('sdm', 'Schiedam Centrum', ['1'])
    .station('mt', 'Metro Town', [null, null], { mode: 'metro' })
    .trip('SPR 5015', [
      ['sdm', '1', '07:59'],
      ['rtd', '6', '08:03', '08:04'],
    ])
    .trip('SPR 28527', [
      ['rtd', '14', '08:05'],
      ['sdm', '1', '08:30'],
    ])
    .trip('MET 1', [
      ['rtd', null, '08:06'],
      ['mt', null, '08:20'],
    ])
    .build();
  const coords: Record<string, [number, number]> = {
    'rtd-6': [51.9248, 4.46864],
    'rtd-14': [51.92544, 4.46833],
    'rtd-5a': [51.9247, 4.4687],
    'rtd-5b': [51.9247, 4.4687],
    'rtd-m': [51.92395, 4.47],
  };
  const snapshot: TimetableSnapshot = {
    ...net.snapshot,
    platforms: net.snapshot.platforms.map((p) => {
      const c = coords[p.id];
      return c === undefined ? p : { ...p, lat: c[0], lon: c[1] };
    }),
  };
  return { net, snapshot };
}

function ctxFor(
  snapshot: TimetableSnapshot,
  from: number,
  to: number,
  inTrip: number,
  outTrip: number,
  profile: MobilityProfile = running,
  at = 1797231780,
): TransferContext {
  return {
    complexIdx: snapshot.platforms[from]!.complexIdx,
    fromPlatformIdx: from,
    toPlatformIdx: to,
    profile,
    at,
    inboundTripIdx: inTrip,
    onwardTripIdx: outTrip,
  };
}

const path = (over: Partial<PathFeatures> = {}): PathFeatures => ({
  horizontal_m: 100,
  stairs_up_rise_m: 0,
  stairs_down_rise_m: 0,
  escalators: [],
  lifts: 0,
  safety_flags: [],
  geometry: 'osm',
  segments: [],
  ...over,
});

function artefact(
  complexId: string,
  pairs: StationArtefact['pairs'],
  onPlatformM = 30,
): StationArtefact {
  return {
    format_version: 1,
    complex_id: complexId,
    name: 'x',
    coverage: 'osm-routed',
    osm_timestamp: null,
    source_sha256: null,
    builder_version: 'test',
    on_platform_default_m: onPlatformM,
    platforms: [],
    pairs,
    unmapped_platforms: [],
    notes: [],
  };
}

describe('geometry', () => {
  it('measures great-circle distance', () => {
    expect(distanceM(52, 5, 52, 5)).toBe(0);
    // One degree of latitude is about 111.2 km.
    expect(distanceM(52, 5, 53, 5)).toBeCloseTo(111195, -1);
    expect(distanceM(51.9248, 4.46864, 51.92544, 4.46833)).toBeCloseTo(74, 0);
  });

  it('reads the base number of a platform code', () => {
    expect(baseNumber('5a')).toBe('5');
    expect(baseNumber('14')).toBe('14');
    expect(baseNumber('1-2')).toBe('1');
    expect(baseNumber('a')).toBeNull();
    expect(baseNumber(null)).toBeNull();
  });

  it('uses the heuristic table of docs/transfer-model.md', () => {
    const { snapshot, net } = rotterdam();
    const p = (code: string | null) => net.platformIdx('rtd', code);
    const at = (i: number) => snapshot.platforms[i]!;
    // Same platform stop.
    expect(heuristicPath(p('6'), p('6'), at(p('6')), at(p('6')))).toMatchObject({
      horizontal_m: 10,
      stairs_up_rise_m: 0,
      stairs_down_rise_m: 0,
      geometry: 'heuristic',
    });
    // Same base number: one physical platform.
    expect(samePhysicalPlatform(p('5a'), p('5b'), at(p('5a')), at(p('5b')))).toBe(true);
    expect(heuristicPath(p('5a'), p('5b'), at(p('5a')), at(p('5b'))).horizontal_m).toBe(10);
    // Rail to rail: max(150, 1.5 × 74 m) with 6 m down and up.
    expect(heuristicPath(p('6'), p('14'), at(p('6')), at(p('14')))).toMatchObject({
      horizontal_m: 150,
      stairs_up_rise_m: 6,
      stairs_down_rise_m: 6,
    });
    // Rail to metro: max(200, 1.5 × straight line), 8 m down and up.
    const toMetro = heuristicPath(p('6'), p(null), at(p('6')), at(p(null)));
    expect(toMetro).toMatchObject({
      horizontal_m: 200,
      stairs_up_rise_m: 8,
      stairs_down_rise_m: 8,
    });
    // Far apart rail platforms: 1.5 × the straight line wins.
    const far = { ...at(p('14')), lat: at(p('14')).lat + 0.001 };
    expect(heuristicPath(p('6'), p('14'), at(p('6')), far).horizontal_m).toBeGreaterThan(150);
    // Metro to metro, different stops (no platform codes): treated like rail ↔ metro.
    const m1 = net.platformIdx('mt', null);
    const m2 = m1 + 1;
    expect(samePhysicalPlatform(m1, m2, at(m1), at(m2))).toBe(false);
    expect(heuristicPath(m1, m2, at(m1), at(m2)).horizontal_m).toBe(200);
  });
});

describe('pathTimes', () => {
  it('adds flat, stairs, escalators and lifts', () => {
    const p = path({
      horizontal_m: 64,
      stairs_up_rise_m: 5.5,
      stairs_down_rise_m: 6,
      escalators: [{ direction: 'up', length_m: 15, rise_m: 6 }],
      lifts: 1,
    });
    const t = pathTimes(p, running);
    expect(t.horizontalS).toBeCloseTo(20);
    expect(t.verticalS).toBeCloseTo(
      10 + 10 + ESCALATOR_ENTRY_S + 15 / (ESCALATOR_BELT_MPS + 1.0) + LIFT_COST_S,
    );
  });

  it('gives standing escalator users only the belt speed', () => {
    const p = path({
      horizontal_m: 0,
      escalators: [{ direction: 'down', length_m: 10, rise_m: 4 }],
    });
    expect(pathTimes(p, DEFAULT_PROFILES.relaxed).verticalS).toBeCloseTo(3 + 10 / 0.5);
    expect(pathTimes(p, DEFAULT_PROFILES.relaxed).horizontalS).toBe(0);
  });

  it('never divides zero distance by a zero speed', () => {
    const still: MobilityProfile = { ...running, flatPaceMps: 0, stairUpMps: 0, stairDownMps: 0 };
    expect(pathTimes(path({ horizontal_m: 0 }), still)).toEqual({ horizontalS: 0, verticalS: 0 });
  });
});

describe('PathCatalog', () => {
  it('falls back to the heuristic without an artefact and rejects pairs across complexes', () => {
    const { snapshot, net } = rotterdam();
    const catalog = new PathCatalog(snapshot, new Map());
    const pair = catalog.pair(net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'));
    expect(pair).toMatchObject({ onPlatformM: 20, complexIdx: 0 });
    expect(pair?.paths[0]?.geometry).toBe('heuristic');
    // Cached: the same object comes back.
    expect(catalog.pair(net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'))).toBe(pair);
    expect(catalog.pair(net.platformIdx('rtd', '6'), net.platformIdx('sdm', '1'))).toBeNull();
    expect(catalog.pair(-1, 0)).toBeNull();
    expect(catalog.pair(0, 9999)).toBeNull();
  });

  it('uses artefact paths, the fastest per profile, and lifts only without alternative', () => {
    const { snapshot, net } = rotterdam();
    const stairs = path({ horizontal_m: 60, stairs_down_rise_m: 6, stairs_up_rise_m: 6 });
    const longFlat = path({ horizontal_m: 160 });
    const lift = path({ horizontal_m: 10, lifts: 1 });
    const stations = new Map([
      [
        'stoparea:rtd',
        artefact('stoparea:rtd', [
          { from_platform_id: 'rtd-6', to_platform_id: 'rtd-14', paths: [stairs, longFlat, lift] },
          { from_platform_id: 'rtd-14', to_platform_id: 'rtd-6', paths: [lift] },
        ]),
      ],
    ]);
    const catalog = new PathCatalog(snapshot, stations);
    const six = net.platformIdx('rtd', '6');
    const fourteen = net.platformIdx('rtd', '14');
    expect(catalog.pair(six, fourteen)?.paths).toEqual([stairs, longFlat]);
    expect(catalog.pair(six, fourteen)?.onPlatformM).toBe(30);
    expect(catalog.pair(fourteen, six)?.paths).toEqual([lift]);
    // Running: 60/3.2 + 6/0.6 + 6/0.55 = 39.6 s beats 160/3.2 = 50 s.
    expect(catalog.select(six, fourteen, running)?.path).toBe(stairs);
    // With very slow stairs the long flat path wins.
    const slowStairs: MobilityProfile = { ...running, stairUpMps: 0.05, stairDownMps: 0.05 };
    expect(catalog.select(six, fourteen, slowStairs)?.path).toBe(longFlat);
    // Selection is cached per profile object.
    expect(catalog.select(six, fourteen, running)).toBe(catalog.select(six, fourteen, running));
    // A pair missing from the artefact uses the heuristic, with the artefact's on-platform metres.
    const toMetro = catalog.pair(six, net.platformIdx('rtd', null));
    expect(toMetro?.paths[0]?.geometry).toBe('heuristic');
    expect(toMetro?.onPlatformM).toBe(30);
    expect(catalog.select(six, net.platformIdx('sdm', '1'), running)).toBeNull();
  });
});

describe('modes', () => {
  const { snapshot, net } = rotterdam();

  it('finds the mode of a trip, or of the platform without a trip', () => {
    expect(tripMode(snapshot, net.tripIdx('MET 1'), 0)).toBe('metro');
    expect(tripMode(snapshot, -1, net.platformIdx('rtd', null))).toBe('metro');
    expect(tripMode(snapshot, -1, net.platformIdx('rtd', '6'))).toBe('rail');
  });

  it('takes the door lead of the mode, or the largest lead for an unknown mode', () => {
    const modes: ModeConfig = {
      ...TEST_MODE_CONFIG,
      modes: [
        { ...TEST_MODE_CONFIG.modes[0], door_close_lead_s: 20 },
        { ...TEST_MODE_CONFIG.modes[0], mode: 'metro', door_close_lead_s: 25 },
      ],
    };
    expect(doorLeadS(modes, 'rail')).toBe(20);
    expect(doorLeadS(modes, 'ferry')).toBe(25);
  });

  it('applies the NS-style defaults, and says where they come from', () => {
    const rtd = snapshot.complexes[0]!;
    const iff = { ...rtd, standardChangeS: 240 };
    expect(defaultChangeS(TEST_MODE_CONFIG, rtd, 'rail', 'rail')).toBe(180);
    expect(describeDefaultChange(TEST_MODE_CONFIG, rtd, 'rail', 'rail')).toContain(
      '180 s (default for rail',
    );
    expect(defaultChangeS(TEST_MODE_CONFIG, iff, 'rail', 'rail')).toBe(240);
    expect(describeDefaultChange(TEST_MODE_CONFIG, iff, 'rail', 'rail')).toContain(
      'standard change time',
    );
    expect(defaultChangeS(TEST_MODE_CONFIG, rtd, 'metro', 'metro')).toBe(120);
    // The IFF time is for trains only.
    expect(defaultChangeS(TEST_MODE_CONFIG, iff, 'metro', 'metro')).toBe(120);
    expect(describeDefaultChange(TEST_MODE_CONFIG, iff, 'metro', 'metro')).toContain(
      'default for metro',
    );
    expect(defaultChangeS(TEST_MODE_CONFIG, rtd, 'rail', 'metro')).toBe(300);
    expect(describeDefaultChange(TEST_MODE_CONFIG, rtd, 'rail', 'metro')).toContain(
      'between rail and metro',
    );
    // A mode without configuration falls back to the cross-mode time.
    expect(defaultChangeS(TEST_MODE_CONFIG, rtd, 'tram', 'tram')).toBe(300);
    expect(describeDefaultChange(TEST_MODE_CONFIG, rtd, 'tram', 'tram')).toContain(
      'between tram and tram',
    );
  });
});

describe('calibration look-ups', () => {
  const { snapshot, net } = rotterdam();
  const six = net.platformIdx('rtd', '6');
  const fourteen = net.platformIdx('rtd', '14');
  // 2026-12-14 08:03 (Monday, peak) in Amsterdam.
  const at = 1797231780;
  const calibration: CalibrationState = {
    version: 1,
    personal: { running: { alpha: 1.1, n: 12 } } as CalibrationState['personal'],
    pairs: {
      'stoparea:rtd|rtd-6|rtd-14|weekday-peak': { betaS: -4, sigmaS: 6, n: 10 },
      'stoparea:rtd|rtd-6|rtd-14|weekend': { betaS: 2, sigmaS: 6, n: 3 },
    },
  };

  it('finds α per profile and β per pair and time bucket', () => {
    expect(pairCalibration(snapshot, calibration, 'running', six, fourteen, at)).toEqual({
      alpha: 1.1,
      betaS: -4,
      n: 10,
    });
    expect(pairCalibration(snapshot, calibration, 'sprint', fourteen, six, at)).toEqual({
      alpha: 1,
      betaS: 0,
      n: 0,
    });
  });

  it('knows which pairs have a time-dependent entry, ignoring unknown platforms', () => {
    const withUnknown: CalibrationState = {
      ...calibration,
      pairs: {
        ...calibration.pairs,
        'stoparea:rtd|rtd-99|rtd-6|weekend': { betaS: 1, sigmaS: 1, n: 1 },
      },
    };
    expect([...calibratedPairs(snapshot, withUnknown)]).toEqual([
      six * snapshot.platforms.length + fourteen,
    ]);
  });

  it('counts logged outcomes over all buckets', () => {
    expect(pairOutcomes(snapshot, calibration, six, fourteen)).toBe(13);
    expect(pairOutcomes(snapshot, calibration, fourteen, six)).toBe(0);
  });
});

describe('change rules', () => {
  const base = () =>
    network()
      .station('x', 'X', ['1', '2'])
      .station('y', 'Y', ['1'])
      .trip('A 1', [
        ['y', '1', '08:00'],
        ['x', '1', '08:10'],
      ])
      .trip('A 2', [
        ['y', '1', '08:01'],
        ['x', '1', '08:11'],
      ])
      .trip('B 1', [
        ['x', '2', '08:12'],
        ['y', '1', '08:30'],
      ])
      .trip('B 2', [
        ['x', '2', '08:13'],
        ['y', '1', '08:31'],
      ]);

  type Builder = ReturnType<typeof base>;
  function index(build: (n: Builder) => Builder) {
    const net = build(base()).build();
    return { net, rules: new ChangeRuleIndex(net.snapshot) };
  }

  it('returns none without rules for the pair', () => {
    const { net, rules } = index((n) => n);
    expect(rules.lookup(net.platformIdx('x', '1'), net.platformIdx('x', '2'), 0, 2)).toEqual({
      kind: 'none',
    });
  });

  it('prefers trip + trip over trip + any over generic', () => {
    const { net, rules } = index((n) =>
      n
        .rule('x', '1', '2', 2, { minS: 300 })
        .rule('x', '1', '2', 2, { minS: 240, fromTrip: 'A 1' })
        .rule('x', '1', '2', 0, { fromTrip: 'A 1', toTrip: 'B 1' })
        .rule('x', '1', '2', 2, { minS: 200, toTrip: 'B 2' }),
    );
    const [x1, x2] = [net.platformIdx('x', '1'), net.platformIdx('x', '2')];
    const [a1, a2, b1, b2] = ['A 1', 'A 2', 'B 1', 'B 2'].map((t) => net.tripIdx(t)) as number[];
    expect(rules.lookup(x1, x2, a1!, b1!)).toMatchObject({ kind: 'seconds', seconds: 0 });
    // trip + any and any + trip are one level: the larger time wins.
    expect(rules.lookup(x1, x2, a1!, b2!)).toMatchObject({ kind: 'seconds', seconds: 240 });
    expect(rules.lookup(x1, x2, a2!, b2!)).toMatchObject({ kind: 'seconds', seconds: 200 });
    expect(rules.lookup(x1, x2, a2!, b1!)).toMatchObject({ kind: 'seconds', seconds: 300 });
    // Unknown inbound trip: only rules without an inbound trip apply.
    expect(rules.lookup(x1, x2, -1, b1!)).toMatchObject({ kind: 'seconds', seconds: 300 });
  });

  it('forbids with type 3, which wins within its level', () => {
    const { net, rules } = index((n) =>
      n
        .rule('x', '1', '2', 3, { fromTrip: 'A 1', toTrip: 'B 1' })
        .rule('x', '1', '2', 0, { fromTrip: 'A 1', toTrip: 'B 1' })
        .rule('x', '1', '2', 2, { minS: 60, toTrip: 'B 2' })
        .rule('x', '1', '2', 3, { fromTrip: 'A 2' }),
    );
    const [x1, x2] = [net.platformIdx('x', '1'), net.platformIdx('x', '2')];
    const [a1, a2, b2] = ['A 1', 'A 2', 'B 2'].map((t) => net.tripIdx(t)) as number[];
    expect(rules.lookup(x1, x2, a1!, net.tripIdx('B 1')).kind).toBe('forbidden');
    // The forbidding trip + any rule shadows the any + trip minimum on the same level.
    expect(rules.lookup(x1, x2, a2!, b2!).kind).toBe('forbidden');
  });

  it('skips rules that carry no time', () => {
    const { net, rules } = index((n) =>
      n
        .rule('x', '1', '2', 0)
        .rule('x', '1', '2', 1)
        .rule('x', '1', '2', 2, { fromTrip: 'A 1' })
        .rule('x', '1', '2', 1, { toTrip: 'B 2' }),
    );
    const [x1, x2] = [net.platformIdx('x', '1'), net.platformIdx('x', '2')];
    expect(rules.lookup(x1, x2, net.tripIdx('A 1'), net.tripIdx('B 1')).kind).toBe('none');
    expect(rules.lookup(x1, x2, net.tripIdx('A 2'), net.tripIdx('B 2'))).toMatchObject({
      kind: 'seconds',
      seconds: 0,
    });
  });

  it('describes each rule type', () => {
    const rule = { fromPlatformIdx: 0, toPlatformIdx: 1, fromTripIdx: 0, toTripIdx: 1 };
    expect(describeRule({ ...rule, transferType: 0, minTransferTimeS: null }, 0)).toContain(
      'type 0',
    );
    expect(describeRule({ ...rule, transferType: 1, minTransferTimeS: null }, 0)).toContain(
      'may wait',
    );
    expect(describeRule({ ...rule, transferType: 2, minTransferTimeS: 90 }, 90)).toContain('90 s');
  });
});

describe('personal model', () => {
  it('reproduces the Rotterdam 6 → 14 estimate for running with the whistle (~105 s)', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const ctx = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('rtd', '14'),
      net.tripIdx('SPR 5015'),
      net.tripIdx('SPR 28527'),
      runningWithWhistle,
    );
    const e = models.aggressive.estimate(ctx)!;
    expect(e.breakdown).toEqual({
      alight: 8,
      onPlatform: 20 / 3.2,
      horizontal: 150 / 3.2,
      vertical: 6 / 0.6 + 6 / 0.55,
      gates: 0,
      doorLead: 20,
      reserve: 3,
      calibration: 0,
    });
    expect(e.seconds).toBeCloseTo(105.034, 3);
    const sum = Object.values(e.breakdown).reduce((a, b) => a + b, 0);
    expect(e.seconds).toBeCloseTo(sum, 9);
    expect(e).toMatchObject({ sigmaS: 30, geometry: 'heuristic', safetyFlags: [] });
    expect(e.assumptions).toContain(HEURISTIC_ASSUMPTION);
    expect(e.assumptions[0]).toContain('best door');
    expect(models.aggressive.neededSeconds(ctx)).toBe(e.seconds);
    expect(models.aggressive.kind).toBe('aggressive');
  });

  it('leaves the door lead out by default and puts it in when the profile asks (M11)', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const at = (profile: MobilityProfile) =>
      models.aggressive.estimate(
        ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'), 0, 1, profile),
      )!;
    expect(running.respectDoorCloseLead).toBe(false);
    expect(at(running).breakdown.doorLead).toBe(0);
    expect(at(running).seconds).toBeCloseTo(85.034, 3);
    expect(at(runningWithWhistle).breakdown.doorLead).toBe(20);
    expect(at(runningWithWhistle).seconds - at(running).seconds).toBeCloseTo(20, 9);
    // A profile stored before M11 has no field: treated as off.
    const old = Object.fromEntries(
      Object.entries(runningWithWhistle).filter(([key]) => key !== 'respectDoorCloseLead'),
    ) as unknown as MobilityProfile;
    expect(at(old).breakdown.doorLead).toBe(0);
  });

  it('takes the door lead from the onward trip mode', () => {
    const { snapshot, net } = rotterdam();
    const modes: ModeConfig = {
      ...TEST_MODE_CONFIG,
      modes: [TEST_MODE_CONFIG.modes[0], { ...TEST_MODE_CONFIG.modes[1]!, door_close_lead_s: 7 }],
    };
    const models = createTransferModels({ ...snapshot, modes });
    const ctx = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('rtd', null),
      net.tripIdx('SPR 5015'),
      net.tripIdx('MET 1'),
      runningWithWhistle,
    );
    expect(models.aggressive.estimate(ctx)?.breakdown.doorLead).toBe(7);
  });

  it('applies calibration and shrinks σ with logged outcomes', () => {
    const { snapshot, net } = rotterdam();
    const six = net.platformIdx('rtd', '6');
    const fourteen = net.platformIdx('rtd', '14');
    const calibration: CalibrationState = {
      version: 1,
      personal: { running: { alpha: 1.2, n: 8 } } as CalibrationState['personal'],
      pairs: { 'stoparea:rtd|rtd-6|rtd-14|weekday-peak': { betaS: -5, sigmaS: 9, n: 20 } },
    };
    const models = createTransferModels(snapshot, new Map(), calibration);
    const e = models.aggressive.estimate(ctxFor(snapshot, six, fourteen, 0, 1))!;
    const movement = 20 / 3.2 + 150 / 3.2 + 6 / 0.6 + 6 / 0.55;
    expect(e.breakdown.calibration).toBeCloseTo(0.2 * movement - 5, 9);
    expect(e.sigmaS).toBeCloseTo(30 / Math.sqrt(1 + 20 / 5), 9);
    expect(e.assumptions).toContain('corrected with your logged outcomes (calibration)');
    // α alone (no pair entry) also counts as calibration.
    const other = models.aggressive.estimate(ctxFor(snapshot, fourteen, six, 1, 0))!;
    expect(other.assumptions).toContain('corrected with your logged outcomes (calibration)');
    expect(other.sigmaS).toBe(30);
  });

  it('says when the only path needs a lift, and uses the artefact geometry', () => {
    const { snapshot, net } = rotterdam();
    const stations = new Map([
      [
        'stoparea:rtd',
        artefact('stoparea:rtd', [
          {
            from_platform_id: 'rtd-6',
            to_platform_id: 'rtd-14',
            paths: [path({ lifts: 1, geometry: 'osm+manual', safety_flags: ['crowded'] })],
          },
        ]),
      ],
    ]);
    const models = createTransferModels(snapshot, stations);
    const e = models.aggressive.estimate(
      ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'), 0, 1),
    )!;
    expect(e).toMatchObject({ geometry: 'osm+manual', sigmaS: 8, safetyFlags: ['crowded'] });
    expect(e.assumptions).toContain('uses a lift: no path with stairs or escalators exists');
    expect(e.assumptions).not.toContain(HEURISTIC_ASSUMPTION);
  });

  it('returns null (never a guess) for platforms in different complexes', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const ctx = ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('sdm', '1'), 0, 1);
    expect(models.aggressive.estimate(ctx)).toBeNull();
    expect(models.aggressive.neededSeconds(ctx)).toBeNull();
    expect(models.conservative.estimate(ctx)).toBeNull();
    expect(models.conservative.neededSeconds(ctx)).toBeNull();
  });
});

describe('conservative model', () => {
  it('uses the default change time and reports it as reserve, with the physical path', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const ctx = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('rtd', '14'),
      net.tripIdx('SPR 5015'),
      net.tripIdx('SPR 28527'),
    );
    const e = models.conservative.estimate(ctx)!;
    expect(e.seconds).toBe(180);
    expect(e.breakdown).toEqual({
      alight: 0,
      onPlatform: 0,
      horizontal: 0,
      vertical: 0,
      gates: 0,
      doorLead: 0,
      reserve: 180,
      calibration: 0,
    });
    expect(e.assumptions[0]).toContain('official NS-style change time');
    expect(e).toMatchObject({ geometry: 'heuristic', sigmaS: 30 });
    expect(e.path.horizontal_m).toBe(150);
    expect(models.conservative.neededSeconds(ctx)).toBe(180);
    expect(models.conservative.kind).toBe('conservative');
    // Rail → metro uses the cross-mode time.
    const toMetro = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('rtd', null),
      net.tripIdx('SPR 5015'),
      net.tripIdx('MET 1'),
    );
    expect(models.conservative.neededSeconds(toMetro)).toBe(300);
  });

  it('follows the official rules: designated connections and forbidden changes', () => {
    const net = network()
      .station('x', 'X', ['1', '2'])
      .station('y', 'Y', ['1'])
      .trip('A 1', [
        ['y', '1', '08:00'],
        ['x', '1', '08:10'],
      ])
      .trip('B 1', [
        ['x', '2', '08:11'],
        ['y', '1', '08:30'],
      ])
      .trip('B 2', [
        ['x', '2', '08:20'],
        ['y', '1', '08:40'],
      ])
      .rule('x', '1', '2', 0, { fromTrip: 'A 1', toTrip: 'B 1' })
      .rule('x', '1', '2', 3, { fromTrip: 'A 1', toTrip: 'B 2' })
      .build();
    const models = createTransferModels(net.snapshot);
    const x1 = net.platformIdx('x', '1');
    const x2 = net.platformIdx('x', '2');
    const designated = models.conservative.estimate(ctxFor(net.snapshot, x1, x2, 0, 1))!;
    expect(designated.seconds).toBe(0);
    expect(designated.assumptions[0]).toContain('NS-designated');
    expect(models.conservative.estimate(ctxFor(net.snapshot, x1, x2, 0, 2))).toBeNull();
    expect(models.conservative.neededSeconds(ctxFor(net.snapshot, x1, x2, 0, 2))).toBeNull();
  });
});

describe('neededSecondsOf', () => {
  it('uses the fast path when present, else estimate()', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const ctx = ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'), 0, 1);
    expect(neededSecondsOf(models.aggressive)(ctx)).toBe(models.aggressive.neededSeconds(ctx));
    const plain: TransferModel = {
      kind: 'aggressive',
      estimate: (c) => models.aggressive.estimate(c),
    };
    expect(neededSecondsOf(plain)(ctx)).toBe(models.aggressive.neededSeconds(ctx));
    const never: TransferModel = { kind: 'aggressive', estimate: () => null };
    expect(neededSecondsOf(never)(ctx)).toBeNull();
  });
});

describe('review fixes: the door lead and fixed terms are never eaten', () => {
  const vertical = 6 / 0.6 + 6 / 0.55;
  const movement = 20 / 3.2 + 150 / 3.2 + vertical;

  function calibrated(alpha: number, betaS: number) {
    const { snapshot, net } = rotterdam();
    const calibration: CalibrationState = {
      version: 1,
      personal: { running: { alpha, n: 8 } } as CalibrationState['personal'],
      pairs: { 'stoparea:rtd|rtd-6|rtd-14|weekday-peak': { betaS, sigmaS: 9, n: 20 } },
    };
    const models = createTransferModels(snapshot, new Map(), calibration);
    // With the door-close lead on: calibration must never eat into it.
    const ctx = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('rtd', '14'),
      0,
      1,
      runningWithWhistle,
    );
    return { models, ctx };
  }

  it('lets calibration shrink only the movement, never below zero', () => {
    const { models, ctx } = calibrated(1, -1000);
    const e = models.aggressive.estimate(ctx)!;
    expect(e.breakdown.calibration).toBeCloseTo(-movement, 9);
    // alight 8 + door lead 20 + reserve 3: never reduced.
    expect(e.seconds).toBeCloseTo(8 + 20 + 3, 9);
    expect(models.aggressive.neededSeconds(ctx)).toBeCloseTo(31, 9);
    const sum = Object.values(e.breakdown).reduce((a, b) => a + b, 0);
    expect(e.seconds).toBeCloseTo(sum, 9);
    // α scales the movement: (α − 1) × movement + β when that stays positive.
    const scaled = calibrated(1.2, -5);
    expect(scaled.models.aggressive.estimate(scaled.ctx)!.breakdown.calibration).toBeCloseTo(
      0.2 * movement - 5,
      9,
    );
  });

  it('adds the ticket gates between train and metro (decision M7), and only there', () => {
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const six = net.platformIdx('rtd', '6');
    const metro = net.platformIdx('rtd', null);
    const toMetro = models.aggressive.estimate(
      ctxFor(snapshot, six, metro, net.tripIdx('SPR 5015'), net.tripIdx('MET 1')),
    )!;
    expect(toMetro.breakdown.gates).toBe(GATE_S);
    expect(toMetro.assumptions.some((a) => a.includes('ticket gates'))).toBe(true);
    const sum = Object.values(toMetro.breakdown).reduce((a, b) => a + b, 0);
    expect(toMetro.seconds).toBeCloseTo(sum, 9);
    const fromMetro = models.aggressive.estimate(
      ctxFor(snapshot, metro, six, net.tripIdx('MET 1'), net.tripIdx('SPR 28527')),
    )!;
    expect(fromMetro.breakdown.gates).toBe(GATE_S);
    // No inbound train known (fallbackFrom): the platform's mode decides.
    expect(
      models.aggressive.estimate(ctxFor(snapshot, metro, six, -1, net.tripIdx('SPR 28527')))!
        .breakdown.gates,
    ).toBe(GATE_S);
    expect(
      models.aggressive.estimate(ctxFor(snapshot, six, net.platformIdx('rtd', '14'), 0, 1))!
        .breakdown.gates,
    ).toBe(0);
    expect(gatesS('rail', 'metro')).toBe(10);
    expect(gatesS('metro', 'metro')).toBe(0);
    expect(gatesS('rail', 'tram')).toBe(0);
    // The official time has no separate gate term (it is all reserve).
    expect(
      models.conservative.estimate(ctxFor(snapshot, six, metro, 0, net.tripIdx('MET 1')))!.breakdown
        .gates,
    ).toBe(0);
  });

  it('computes the pace that uses up exactly the available time, calibration included', () => {
    const { models, ctx } = calibrated(1.2, -5);
    const fixed = 8 + 20 + 3;
    const pace = models.aggressive.requiredPaceMps(ctx, 120)!;
    // At that pace: fixed + α × (170 m / pace + vertical) + β = 120.
    expect(fixed + 1.2 * (170 / pace + vertical) - 5).toBeCloseTo(120, 9);
    // Fixed terms alone exceed the time available: no pace helps.
    expect(models.aggressive.requiredPaceMps(ctx, 30)).toBeNull();
    // Vertical movement alone already takes too long.
    expect(models.aggressive.requiredPaceMps(ctx, fixed + 1)).toBeNull();
    const { snapshot, net } = rotterdam();
    const plain = createTransferModels(snapshot);
    const elsewhere = ctxFor(
      snapshot,
      net.platformIdx('rtd', '6'),
      net.platformIdx('sdm', '1'),
      0,
      1,
    );
    expect(plain.aggressive.requiredPaceMps(elsewhere, 120)).toBeNull();
    // Nothing to walk on the flat: no pace to require.
    const noWalk = new Map([
      [
        'stoparea:rtd',
        artefact(
          'stoparea:rtd',
          [
            {
              from_platform_id: 'rtd-6',
              to_platform_id: 'rtd-14',
              paths: [path({ horizontal_m: 0, stairs_up_rise_m: 3 })],
            },
          ],
          0,
        ),
      ],
    ]);
    const flat = createTransferModels(snapshot, noWalk);
    expect(
      flat.aggressive.requiredPaceMps(
        ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'), 0, 1),
        120,
      ),
    ).toBeNull();
  });
});

describe('review fixes: invalid inputs fail loudly', () => {
  const ok = DEFAULT_PROFILES.sprint;

  it('refuses profiles that could undercut the door lead', () => {
    const bad: Partial<MobilityProfile>[] = [
      { personalReserveS: -20 },
      { alightS: Number.NaN },
      { flatPaceMps: 0 },
      { stairUpMps: -1 },
      { stairDownMps: Number.POSITIVE_INFINITY },
      { escalator: { mode: 'walk', addedSpeedMps: -0.5 } },
      { escalator: { mode: 'fly' as 'walk', addedSpeedMps: 1 } },
      { confidenceFloor: 2 },
      { confidenceFloor: -0.1 },
      { respectDoorCloseLead: 'yes' as unknown as boolean },
    ];
    for (const change of bad) {
      expect(() => validateProfile({ ...ok, ...change })).toThrow(TransferInputError);
    }
    expect(() => validateProfile({ ...ok, confidenceFloor: 0.8 })).not.toThrow();
    const checkedTwice = { ...ok };
    validateProfile(checkedTwice);
    expect(() => validateProfile(checkedTwice)).not.toThrow();
    // Through the models: the estimate refuses instead of computing.
    const { snapshot, net } = rotterdam();
    const models = createTransferModels(snapshot);
    const ctx = {
      ...ctxFor(snapshot, net.platformIdx('rtd', '6'), net.platformIdx('rtd', '14'), 0, 1),
      profile: { ...ok, personalReserveS: -20 },
    };
    expect(() => models.aggressive.estimate(ctx)).toThrow(/personalReserveS/);
  });

  it('refuses an empty, disabled or invalid mode config at model creation', () => {
    const { snapshot } = rotterdam();
    const rail = TEST_MODE_CONFIG.modes[0];
    const modes = (list: ModeConfig['modes'][number][], cross = 300) =>
      ({ ...TEST_MODE_CONFIG, cross_mode_change_s: cross, modes: list }) as unknown as ModeConfig;
    expect(() => createTransferModels({ ...snapshot, modes: modes([]) })).toThrow(
      /no enabled mode/,
    );
    expect(() =>
      createTransferModels({ ...snapshot, modes: modes([{ ...rail, enabled: false }]) }),
    ).toThrow(/no enabled mode/);
    expect(() =>
      createTransferModels({ ...snapshot, modes: modes([{ ...rail, door_close_lead_s: -5 }]) }),
    ).toThrow(/for rail/);
    expect(() => createTransferModels({ ...snapshot, modes: modes([rail], Number.NaN) })).toThrow(
      TransferInputError,
    );
    expect(() => validateModes(TEST_MODE_CONFIG)).not.toThrow();
  });

  it('refuses calibration that is not a finite, positive correction', () => {
    const { snapshot } = rotterdam();
    const cal = (personal: object, pairs: object) =>
      ({ version: 1, personal, pairs }) as unknown as CalibrationState;
    expect(() =>
      createTransferModels(snapshot, new Map(), cal({ running: { alpha: 0, n: 1 } }, {})),
    ).toThrow(/profile 'running'/);
    expect(() =>
      validateCalibration(cal({}, { 'x|a|b|weekend': { betaS: Number.NaN, sigmaS: 1, n: 1 } })),
    ).toThrow(/pair/);
    expect(() =>
      validateCalibration(cal({}, { 'x|a|b|weekend': { betaS: 1, sigmaS: 1, n: -1 } })),
    ).toThrow(TransferInputError);
    expect(() =>
      validateCalibration(
        cal({ running: { alpha: 1.1, n: 3 } }, { 'x|a|b|weekend': { betaS: -4, sigmaS: 1, n: 2 } }),
      ),
    ).not.toThrow();
  });
});
