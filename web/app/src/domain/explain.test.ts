// What a chance depends on and what an estimate assumes, written from the server's codes in both
// languages: every code has a text with no placeholder left, an unknown code shows the server's
// English sentence, and the recorded sample's transfer detail reads in Dutch.
import { screen, within } from '@testing-library/react';
import {
  ASSUMPTION_PARAMS,
  RISK_DRIVER_PARAMS,
  type Assumption,
  type RiskDriver,
} from '@sprinter/contracts';
import { describe, expect, it } from 'vitest';
import { setLanguageChoice, t, type Key, type Locale } from '../i18n/index.ts';
import { BEST_BET, renderApp, SAMPLE, saveSearch, freshStore } from '../test/helpers.tsx';
import { assumptionText, riskDriverText } from './explain.ts';
import { driverText, whistleWarning } from './present.ts';

/** A value of the right kind for each parameter name the codes use. */
const SAMPLE_PARAMS: Readonly<Record<string, unknown>> = {
  level: 'series_station_bucket',
  samples: 2364,
  bucket: 'weekday-peak',
  delayS: 240,
  sigmaS: 10,
  geometry: 'osm+manual',
  percent: 18,
  ageS: 75,
  personalS: 64,
  availableS: 58.5,
  officialS: 180,
  intoS: 6,
  leadS: 20,
  seconds: 10,
  speedFactor: 0.93,
  speedOutcomes: 6.8,
  pairCorrectionS: -6,
  pairOutcomes: 4,
  waitS: 45,
  until: Date.UTC(2026, 11, 14, 7, 12) / 1000,
  complexId: 'stoparea:17894',
  stationName: 'Rotterdam Centraal',
  mode: 'metro',
  fromMode: 'rail',
  toMode: 'metro',
  coach: 3,
  coaches: 8,
  unit: 1,
  units: 2,
  source: 'stop-board',
  shortS: 7,
  defaultS: 120,
};

/** Parameters whose sample value depends on the code. */
const CODE_PARAMS: Readonly<Record<string, Record<string, unknown>>> = {
  'inbound-delay.line-history': { level: 'line_stop_bucket', samples: 812 },
};

const params = (names: readonly string[]): Record<string, unknown> =>
  Object.fromEntries(names.map((n) => [n, SAMPLE_PARAMS[n]]));

const driver = (code: string): RiskDriver =>
  ({
    kind: code.split('.')[0],
    code,
    detail: 'the server sentence',
    params: {
      ...params(RISK_DRIVER_PARAMS[code as keyof typeof RISK_DRIVER_PARAMS]),
      ...CODE_PARAMS[code],
    },
  }) as unknown as RiskDriver;

const assumption = (code: string): Assumption =>
  ({
    code,
    text: 'the server sentence',
    params: params(ASSUMPTION_PARAMS[code as keyof typeof ASSUMPTION_PARAMS]),
  }) as unknown as Assumption;

describe.each(['en', 'nl'] as const)('in %s', (locale: Locale) => {
  it.each(Object.keys(RISK_DRIVER_PARAMS))('risk driver %s has its own text', (code) => {
    setLanguageChoice(locale);
    for (const name of RISK_DRIVER_PARAMS[code as keyof typeof RISK_DRIVER_PARAMS]) {
      expect(SAMPLE_PARAMS[name], name).toBeDefined();
    }
    const text = riskDriverText(driver(code));
    expect(text).not.toBe('the server sentence');
    expect(text).not.toMatch(/[{}]|undefined|NaN/);
  });

  it.each(Object.keys(ASSUMPTION_PARAMS))('assumption %s has its own text', (code) => {
    setLanguageChoice(locale);
    for (const name of ASSUMPTION_PARAMS[code as keyof typeof ASSUMPTION_PARAMS]) {
      expect(SAMPLE_PARAMS[name], name).toBeDefined();
    }
    const text = assumptionText(assumption(code));
    expect(text).not.toBe('the server sentence');
    expect(text).not.toMatch(/[{}]|undefined|NaN/);
  });
});

describe('writing explanations', () => {
  it('fills in the parameters in each language', () => {
    expect(riskDriverText(driver('inbound-delay.history'))).toBe(
      'inbound arrival delay (history: this train series at this station on weekdays at peak hours, 2364 arrivals)',
    );
    expect(riskDriverText(driver('official-only.change-time'))).toBe(
      "meets NS's change time (180 s), but your profile needs 64 s for the 59 s available",
    );
    expect(assumptionText(assumption('learned.speed-and-pair'))).toBe(
      'includes a correction learned from your logged outcomes: speed ×0.93 (from 6.8 outcomes); this platform pair on weekdays at peak hours −6 s (from 4 outcomes)',
    );
    expect(assumptionText(assumption('official.default-between-modes'))).toBe(
      'official NS-style change time: 10 s (a change between train and metro)',
    );
    expect(assumptionText(assumption('official.relaxed-floor'))).toBe(
      "no official change time here: 10 s is Sprinter's walking estimate for a relaxed walker, not an NS time (longer than the 120 s default)",
    );
    // Any mode can arrive with live data (a train, metro, tram or bus): no mode is named.
    expect(riskDriverText(driver('inbound-delay.realtime'))).toBe(
      'the vehicle you arrive on is running 4 min late (live data)',
    );
    setLanguageChoice('nl');
    expect(riskDriverText(driver('inbound-delay.realtime'))).toBe(
      'het voertuig waarmee je aankomt heeft 4 min vertraging (live-gegevens)',
    );
    expect(assumptionText(assumption('learned.speed'))).toBe(
      'inclusief een correctie die is geleerd van je vastgelegde uitkomsten: snelheid ×0,93 (uit 6,8 uitkomsten)',
    );
    expect(assumptionText(assumption('calibration-wait'))).toBe(
      'inclusief 45 s wachten tot 08:12: vanaf dan loop je hier volgens je vastgelegde uitkomsten sneller (meegeteld in de correctie)',
    );
  });

  it('says why a change from a tram, metro or other non-rail ride has no chance', () => {
    const otherMode = (mode: unknown) =>
      riskDriverText({
        ...driver('no-delay-history.other-mode'),
        params: { mode },
      } as unknown as RiskDriver);
    expect(riskDriverText(driver('no-delay-history.tram'))).toBe('no delay history for tram yet');
    expect(riskDriverText(driver('no-delay-history.bus'))).toBe('no delay history for bus yet');
    expect(otherMode('bus')).toBe('no delay history for bus yet');
    // A mode the app has no word for: the server's sentence.
    expect(otherMode('cable-car')).toBe('the server sentence');
    expect(assumptionText(assumption('gates'))).toBe(
      'includes 10 s to check out and in at the ticket gates or card readers (a change between train, metro, tram or bus)',
    );
    setLanguageChoice('nl');
    expect(riskDriverText(driver('no-delay-history.tram'))).toBe(
      'nog geen vertragingshistorie voor de tram',
    );
    expect(riskDriverText(driver('no-delay-history.bus'))).toBe(
      'nog geen vertragingshistorie voor de bus',
    );
    expect(otherMode('ferry')).toBe(
      'nog geen vertragingshistorie voor deze vervoerssoort (veerboot)',
    );
    expect(assumptionText(assumption('gates'))).toBe(
      'inclusief 10 s om uit en in te checken bij de poortjes of incheckpalen (een overstap tussen trein, metro, tram of bus)',
    );
  });

  it('says why a change onto a bus at an estimated time has no chance', () => {
    expect(riskDriverText(driver('bus-time-approximate'))).toBe(
      "the bus's time at this stop is an estimate: it may leave early, so the chance is not estimated",
    );
    setLanguageChoice('nl');
    expect(riskDriverText(driver('bus-time-approximate'))).toBe(
      'de tijd van de bus bij deze halte is een schatting: hij kan eerder vertrekken, dus de kans wordt niet geschat',
    );
  });

  it('says why a change over a level crossing has no chance', () => {
    expect(riskDriverText(driver('level-crossing'))).toBe(
      "this walk crosses train tracks at a level crossing: the barriers may close for the train you're running to",
    );
    setLanguageChoice('nl');
    expect(riskDriverText(driver('level-crossing'))).toBe(
      'deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen',
    );
  });

  it("names a metro, tram or bus line's delay history at each level", () => {
    const history = (level: unknown, bucket: unknown, samples = 812) =>
      riskDriverText({
        ...driver('inbound-delay.line-history'),
        params: { level, samples, bucket },
      } as unknown as RiskDriver);
    expect(history('line_stop_bucket', 'weekday-peak')).toBe(
      'inbound arrival delay (history of this line at this stop on weekdays at peak hours: 812 recorded arrivals in an 8-week period)',
    );
    expect(history('line_stop', null)).toBe(
      'inbound arrival delay (history of this line at this stop: 812 recorded arrivals in an 8-week period)',
    );
    expect(history('line_bucket', 'weekend')).toContain('history of this line at weekends');
    expect(history('line', null, 1)).toBe(
      'inbound arrival delay (history of all stops of this line: 1 recorded arrival in an 8-week period)',
    );
    // A rail level, or a level the app does not know: the server's sentence.
    expect(history('station', null)).toBe('the server sentence');
    setLanguageChoice('nl');
    expect(history('line_stop_bucket', 'weekday-offpeak')).toBe(
      'aankomstvertraging (historie van deze lijn bij deze halte op werkdagen buiten de spits: 812 vastgelegde aankomsten in een periode van 8 weken)',
    );
    expect(history('line', null)).toContain('historie van alle haltes van deze lijn');
  });

  it('names the time of day from the bucket, and says "at this time of day" without one', () => {
    const history = (bucket: unknown, level = 'station_bucket') =>
      riskDriverText({
        ...driver('inbound-delay.history'),
        params: { level, samples: 12001, bucket },
      } as unknown as RiskDriver);
    expect(history('weekday-peak')).toBe(
      'inbound arrival delay (history: this station on weekdays at peak hours, 12,001 arrivals)',
    );
    expect(history('weekend')).toContain('this station at weekends');
    expect(history(null)).toContain('this station at this time of day');
    expect(history('holiday')).toContain('this station at this time of day');
    expect(history(null, 'station')).toContain('(history: this station, 12,001 arrivals)');
    setLanguageChoice('nl');
    expect(history('weekday-peak')).toContain('dit station op werkdagen in de spits');
    expect(history('weekday-offpeak')).toContain('dit station op werkdagen buiten de spits');
    expect(history(null)).toContain('dit station op dit moment van de dag');
  });

  it("shows the server's English sentence for a code the app does not know", () => {
    setLanguageChoice('nl');
    const newer = { ...driver('lift-required'), code: 'lift-broken', detail: 'the lift is out' };
    expect(riskDriverText(newer as unknown as RiskDriver)).toBe('the lift is out');
    const other = { code: 'new-assumption', params: {}, text: 'a new assumption' };
    expect(assumptionText(other as unknown as Assumption)).toBe('a new assumption');
  });

  it.each(['constructor', '__proto__', 'toString', 'hasOwnProperty', 'valueOf'])(
    "a code named like a built-in property (%s) shows the server's sentence",
    (code) => {
      const d = { ...driver('lift-required'), code, detail: 'server sentence' };
      expect(riskDriverText(d as unknown as RiskDriver)).toBe('server sentence');
      const a = { code, params: {}, text: 'server text' };
      expect(assumptionText(a as unknown as Assumption)).toBe('server text');
    },
  );

  it('keeps the whistle warning for boarding after the whistle', () => {
    setLanguageChoice('nl');
    expect(driverText(driver('boards-after-whistle'))).toBe(whistleWarning());
  });
});

describe('the transfer detail', () => {
  it("shows the sample's chance drivers and assumptions in Dutch", async () => {
    setLanguageChoice('nl');
    const store = await freshStore();
    await saveSearch(store);
    const bet = SAMPLE.result.aggressive[BEST_BET];
    const leg = bet?.legs.findIndex((l) => l.kind === 'transfer' && l.tight) ?? -1;
    expect(leg).toBeGreaterThan(0);
    await renderApp({ store, hash: `#/bet/${BEST_BET}/transfer/${leg}` });
    const drivers = await screen.findByRole('region', { name: 'Waar de kans van afhangt' });
    const items = within(drivers)
      .getAllByRole('listitem')
      .map((li) => li.textContent);
    expect(items).toEqual([
      'aankomstvertraging van je trein (historie: deze treinserie op dit station op werkdagen buiten de spits, 2364 aankomsten)',
      'overstaptijd ± 10 s (stationskaart van OpenStreetMap)',
      'sporen nog niet bevestigd door live-gegevens',
    ]);
    const assumptions = screen.getByRole('region', { name: 'Aannames' });
    expect(
      within(assumptions).getByText(/gaat ervan uit dat je bij de beste deur staat/),
    ).toBeVisible();
  });
});

describe('an explanation the app does not fully understand', () => {
  // A known code with a renamed parameter, a new value, or missing parameters (a newer or older
  // server): the server's English sentence, never a crash or a half-filled text.
  it.each([
    [
      'a renamed parameter',
      { code: 'inbound-delay.history', params: { lvl: 'station', samples: 3 } },
    ],
    ['a new level', { code: 'inbound-delay.history', params: { level: 'line_hour', samples: 3 } }],
    ['a missing number', { code: 'model-uncertainty', params: { geometry: 'osm' } }],
    ['a new path source', { code: 'model-uncertainty', params: { sigmaS: 10, geometry: 'lidar' } }],
    ['a number that is text', { code: 'realtime-stale', params: { ageS: 'old' } }],
    ['no parameters at all', { code: 'platform-change-likely', params: null }],
  ])('a risk driver with %s', (_, driver) => {
    const d = { kind: 'x', detail: 'the server sentence', ...driver } as unknown as RiskDriver;
    expect(riskDriverText(d)).toBe('the server sentence');
    setLanguageChoice('nl');
    expect(riskDriverText(d)).toBe('the server sentence');
  });

  it.each([
    [
      'a new mode',
      { code: 'official.default-for-mode', params: { seconds: 180, mode: 'hovercraft' } },
    ],
    ['a renamed parameter', { code: 'gates', params: { secs: 10 } }],
    [
      'a time that is not a number',
      { code: 'calibration-wait', params: { waitS: 30, until: null } },
    ],
  ])('an assumption with %s', (_, assumption) => {
    const a = { text: 'the server sentence', ...assumption } as unknown as Assumption;
    expect(assumptionText(a)).toBe('the server sentence');
  });

  it('a message key the dictionaries do not have is shown as the key, never a crash', () => {
    const anyKey = t as (key: Key) => string;
    expect(anyKey('explain.nothing.here' as Key)).toBe('explain.nothing.here');
  });
});
