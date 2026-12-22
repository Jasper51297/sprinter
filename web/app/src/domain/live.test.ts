import type { LiveResponse, LiveTrainState, TransferLeg } from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import {
  assessLive,
  liveObservationOf,
  liveRequestFor,
  liveWarnings,
  liveWarningText,
  parseLiveResponse,
  type LiveTarget,
} from './live.ts';
import { setLanguageChoice } from '../i18n/index.ts';
import { whistleWarning } from './present.ts';

const ARR = 1_800_000_000;
const DEP = ARR + 120;
const target: LiveTarget = {
  serviceDate: '20261211',
  stationCode: 'ut',
  stationName: 'Utrecht Centraal',
  inbound: { label: 'IC 2811', trainNumber: '2811', plannedArrival: ARR },
  onward: { label: 'IC 3511', trainNumber: '3511', plannedDeparture: DEP, plannedPlatform: '19' },
  neededS: 55,
  doorLeadS: 20,
  respectDoorCloseLead: true,
  warnings: [],
};
/** Decision M11: the profile does not respect the whistle (the app's default). */
const noWhistle: LiveTarget = { ...target, neededS: 35, respectDoorCloseLead: false };

function train(
  number: string,
  fetchedAt: number,
  stop: Partial<LiveTrainState['stops'][number]>,
): LiveTrainState {
  return {
    train_number: number,
    service_date: '20261211',
    fetched_at: fetchedAt,
    source: 'ns',
    stops: [
      {
        station_code: 'UT',
        planned_arrival: null,
        actual_arrival: null,
        planned_departure: null,
        actual_departure: null,
        planned_platform: null,
        actual_platform: null,
        cancelled: false,
        ...stop,
      },
    ],
  };
}

function response(
  now: number,
  opts: {
    inDelay?: number;
    outDelay?: number;
    platform?: string;
    age?: number;
    cancel?: boolean;
  } = {},
): LiveResponse {
  const fetched = now - (opts.age ?? 5);
  return {
    trains: [
      train('2811', fetched, {
        planned_arrival: ARR,
        actual_arrival: ARR + (opts.inDelay ?? 0),
        planned_platform: '18',
      }),
      train('3511', fetched, {
        planned_departure: DEP,
        actual_departure: DEP + (opts.outDelay ?? 0),
        planned_platform: '19',
        actual_platform: opts.platform ?? null,
        cancelled: opts.cancel ?? false,
      }),
    ],
  };
}

const NOW = ARR - 300;

describe('liveRequestFor', () => {
  it('sends the two train numbers and the service date', () => {
    expect(liveRequestFor(target)).toEqual({
      service_date: '20261211',
      train_numbers: ['2811', '3511'],
    });
  });

  it('drops trains without a number (metro) and gives up when none is left', () => {
    const metro = { ...target, onward: { ...target.onward, trainNumber: null } };
    expect(liveRequestFor(metro)?.train_numbers).toEqual(['2811']);
    const none = { ...metro, inbound: { ...metro.inbound, trainNumber: null } };
    expect(liveRequestFor(none)).toBeNull();
  });
});

describe('assessLive', () => {
  it('says GO with fresh data and enough slack', () => {
    const a = assessLive({ target, response: response(NOW), now: NOW });
    expect(a.verdict).toBe('GO');
    expect(a.slackS).toBe(65);
    expect(a.boardingClosesAt).toBe(DEP - 20);
    expect(a.platform).toEqual({ code: '19', liveCode: '19', changed: false, confirmed: true });
  });

  it('says TIGHT when slack is under 30 s', () => {
    const a = assessLive({ target, response: response(NOW, { inDelay: 40 }), now: NOW });
    expect(a.verdict).toBe('TIGHT');
    expect(a.inboundDelayS).toBe(40);
  });

  it('says NO-GO when the inbound delay eats the slack', () => {
    const a = assessLive({ target, response: response(NOW, { inDelay: 120 }), now: NOW });
    expect(a.verdict).toBe('NO-GO');
    expect(a.slackS).toBe(-55);
  });

  it('says NO-GO when the onward train is cancelled or boarding has closed', () => {
    expect(
      assessLive({ target, response: response(NOW, { cancel: true }), now: NOW }).verdict,
    ).toBe('NO-GO');
    const late = DEP - 10;
    expect(assessLive({ target, response: response(late), now: late }).verdict).toBe('NO-GO');
  });

  it('without the whistle: boarding until departure, with the warning when it applies', () => {
    // 120 s available, 35 s needed (no door-close lead): 85 s spare, GO, no warning.
    const roomy = assessLive({ target: noWhistle, response: response(NOW), now: NOW });
    expect(roomy).toMatchObject({ verdict: 'GO', afterWhistle: false });
    // Inbound 75 s late: 45 s available, 10 s spare, which is less than the 20 s lead.
    const tight = assessLive({
      target: noWhistle,
      response: response(NOW, { inDelay: 75 }),
      now: NOW,
    });
    expect(tight.verdict).toBe('TIGHT');
    expect(tight.afterWhistle).toBe(true);
    expect(tight.reasons).toContain(whistleWarning());
    // After the whistle but before departure: still possible, with the warning.
    const afterWhistle = DEP - 10;
    const late = assessLive({
      target: noWhistle,
      response: response(afterWhistle),
      now: afterWhistle,
    });
    expect(late.verdict).not.toBe('NO-GO');
    expect(late.afterWhistle).toBe(true);
    expect(assessLive({ target: noWhistle, response: response(DEP), now: DEP }).reasons[0]).toBe(
      'The onward train is leaving now.',
    );
    // Respecting the whistle never shows the warning.
    expect(
      assessLive({ target, response: response(afterWhistle), now: afterWhistle }).afterWhistle,
    ).toBe(false);
  });

  it('is STALE (never GO) when the data is older than 60 s, even with lots of slack', () => {
    const a = assessLive({ target, response: response(NOW, { age: 61, outDelay: 600 }), now: NOW });
    expect(a.verdict).toBe('STALE');
    expect(a.ageS).toBe(61);
    expect(assessLive({ target, response: response(NOW, { age: 60 }), now: NOW }).verdict).toBe(
      'GO',
    );
  });

  it('is STALE without data or when a train is missing', () => {
    expect(assessLive({ target, response: null, now: NOW }).verdict).toBe('STALE');
    const onlyOne = { trains: response(NOW).trains.slice(0, 1) };
    const a = assessLive({ target, response: onlyOne, now: NOW });
    expect(a.verdict).toBe('STALE');
    expect(a.reasons[0]).toContain('3511');
  });

  it('is never GO after a platform change until the walk is re-estimated', () => {
    const r = response(NOW, { platform: '5a' });
    const pending = assessLive({ target, response: r, now: NOW });
    expect(pending.verdict).toBe('TIGHT');
    expect(pending.platform).toEqual({
      code: '5a',
      liveCode: '5a',
      changed: true,
      confirmed: true,
    });
    const none = assessLive({ target, response: r, now: NOW, reestimatedNeededS: null });
    expect(none.verdict).toBe('TIGHT');
    expect(assessLive({ target, response: r, now: NOW, reestimatedNeededS: 80 }).verdict).toBe(
      'GO',
    );
    expect(assessLive({ target, response: r, now: NOW, reestimatedNeededS: 130 }).verdict).toBe(
      'NO-GO',
    );
  });

  it('caps at TIGHT when one side has no live data (metro)', () => {
    const metro = { ...target, onward: { ...target.onward, trainNumber: null } };
    const r = { trains: response(NOW).trains.slice(0, 1) };
    expect(assessLive({ target: metro, response: r, now: NOW }).verdict).toBe('TIGHT');
  });

  it('caps at TIGHT when the onward ride is a tram, and says STALE when both are', () => {
    // Trams have no train number, like metros: no live data on that side.
    const tram = {
      ...target,
      onward: { label: 'Tram', trainNumber: null, plannedDeparture: DEP, plannedPlatform: 'A' },
    };
    const r = { trains: response(NOW).trains.slice(0, 1) };
    const a = assessLive({ target: tram, response: r, now: NOW });
    expect(a.verdict).toBe('TIGHT');
    expect(a.reasons).toContain(
      'One side has no live data (tram, metro or bus): planned times used.',
    );
    const both = { ...tram, inbound: { ...tram.inbound, trainNumber: null } };
    const stale = assessLive({ target: both, response: null, now: NOW });
    expect(stale.verdict).toBe('STALE');
    expect(stale.reasons).toEqual([
      'No live data exists for these rides (tram, metro, bus or no train number).',
    ]);
  });

  it('treats a bus like a tram: no train number, so at most TIGHT on that side', () => {
    // Buses have no NS train number either (NS replacement buses included).
    const bus = {
      ...target,
      onward: { label: 'Bus 12', trainNumber: null, plannedDeparture: DEP, plannedPlatform: 'B' },
    };
    expect(liveRequestFor(bus)?.train_numbers).toEqual(['2811']);
    const r = { trains: response(NOW).trains.slice(0, 1) };
    const a = assessLive({ target: bus, response: r, now: NOW });
    expect(a.verdict).toBe('TIGHT');
    expect(a.reasons).toContain(
      'One side has no live data (tram, metro or bus): planned times used.',
    );
    const fromBus = {
      ...target,
      inbound: {
        label: 'Bus 12',
        trainNumber: null,
        plannedArrival: target.inbound.plannedArrival,
      },
    };
    expect(liveRequestFor(fromBus)?.train_numbers).toEqual([target.onward.trainNumber]);
    const both = { ...bus, inbound: fromBus.inbound };
    expect(liveRequestFor(both)).toBeNull();
    setLanguageChoice('nl');
    expect(assessLive({ target: both, response: null, now: NOW }).reasons).toEqual([
      'Voor deze ritten zijn geen live-gegevens (tram, metro, bus of geen treinnummer).',
    ]);
  });
});

describe('liveObservationOf (what an outcome logged in live mode records)', () => {
  it('records the live platform, the live available time and the re-estimate after a change', () => {
    const r = response(NOW, { platform: '5a', inDelay: 30 });
    const a = assessLive({
      target,
      response: r,
      now: NOW,
      reestimatedNeededS: 80,
      reestimatedMovementS: 55,
    });
    expect(liveObservationOf(a)).toEqual({
      context: {
        platform_code: '5a',
        platform_changed: true,
        available_s: 90,
        needed_s: 80,
        movement_s: 55,
      },
      fetchedAt: NOW - 5,
    });
  });

  it('records no re-estimate without a change, and nothing live without live data', () => {
    const a = assessLive({ target, response: response(NOW), now: NOW });
    expect(liveObservationOf(a)).toEqual({
      context: {
        platform_code: '19',
        platform_changed: false,
        available_s: 120,
        needed_s: null,
        movement_s: null,
      },
      fetchedAt: NOW - 5,
    });
    const none = assessLive({ target, response: null, now: NOW });
    expect(liveObservationOf(none)).toEqual({
      context: {
        platform_code: null,
        platform_changed: false,
        available_s: null,
        needed_s: null,
        movement_s: null,
      },
      fetchedAt: null,
    });
  });

  it('keeps the fetch time of the oldest train state used, also behind a STALE verdict', () => {
    const r = response(NOW, { age: 90 });
    const older = { trains: [r.trains[0]!, { ...r.trains[1]!, fetched_at: NOW - 130 }] };
    const a = assessLive({ target, response: older, now: NOW });
    expect(a.verdict).toBe('STALE');
    expect(a.ageS).toBe(130);
    expect(liveObservationOf(a).fetchedAt).toBe(NOW - 130);
  });

  it('leaves out a platform code the server would refuse', () => {
    const a = assessLive({ target, response: response(NOW, { platform: '5a ' }), now: NOW });
    expect(liveObservationOf(a).context.platform_code).toBeNull();
    expect(liveObservationOf(a).context.platform_changed).toBe(true);
  });

  it('keeps a bus platform range such as B5 - B7', () => {
    const a = assessLive({ target, response: response(NOW, { platform: 'B5 - B7' }), now: NOW });
    expect(liveObservationOf(a).context.platform_code).toBe('B5 - B7');
  });
});

describe('parseLiveResponse', () => {
  it('accepts a contract-shaped response', () => {
    const r = response(NOW);
    expect(parseLiveResponse(JSON.parse(JSON.stringify(r)))).toEqual(r);
  });

  it('rejects anything else', () => {
    expect(parseLiveResponse(null)).toBeNull();
    expect(parseLiveResponse({ trains: 'x' })).toBeNull();
    const bad = JSON.parse(JSON.stringify(response(NOW)));
    bad.trains[0].fetched_at = 'yesterday';
    expect(parseLiveResponse(bad)).toBeNull();
    const badStop = JSON.parse(JSON.stringify(response(NOW)));
    badStop.trains[1].stops[0].actual_platform = 12;
    expect(parseLiveResponse(badStop)).toBeNull();
  });
});

describe('warnings beside the verdict (rule 7)', () => {
  /** A minimal change: only what `liveWarnings` reads. */
  const change = (
    needed: readonly string[],
    personal: readonly string[] | null,
    drivers: readonly string[],
  ): TransferLeg =>
    ({
      needed: { safetyFlags: needed },
      personalNeeded: personal === null ? null : { safetyFlags: personal },
      risk: { pMake: null, band: 'unknown', drivers: drivers.map((kind) => ({ kind })) },
    }) as unknown as TransferLeg;

  it('warns of a level crossing on either walk and of an estimated bus time', () => {
    expect(liveWarnings(change([], [], []))).toEqual([]);
    expect(liveWarnings(change(['tram_tracks', 'crowded'], null, []))).toEqual([]);
    expect(liveWarnings(change(['level_crossing'], null, []))).toEqual(['level-crossing']);
    expect(liveWarnings(change([], ['level_crossing'], []))).toEqual(['level-crossing']);
    expect(
      liveWarnings(change(['level_crossing'], [], ['level-crossing', 'bus-time-approximate'])),
    ).toEqual(['level-crossing', 'bus-time-approximate']);
  });

  it('says what the warning is and that the chance is unknown, in both languages', () => {
    expect(liveWarningText('level-crossing')).toBe(
      "This walk crosses train tracks at a level crossing: the barriers may close for the train you're running to. Chance unknown.",
    );
    expect(liveWarningText('bus-time-approximate')).toBe(
      "The bus's time at this stop is an estimate: it may leave early. Chance unknown.",
    );
    setLanguageChoice('nl');
    expect(liveWarningText('level-crossing')).toBe(
      'Deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen. Kans onbekend.',
    );
    expect(liveWarningText('bus-time-approximate')).toBe(
      'De tijd van de bus bij deze halte is een schatting: hij kan eerder vertrekken. Kans onbekend.',
    );
  });

  it('keeps the verdict on the slack alone', () => {
    const warned: LiveTarget = { ...target, warnings: ['level-crossing'] };
    const now = ARR - 60;
    expect(assessLive({ target, response: response(now), now }).verdict).toBe('GO');
    expect(assessLive({ target: warned, response: response(now), now }).verdict).toBe('GO');
  });
});
