// The nearest stop and train station, worked out on the phone: distances, stations without a
// position or flagged by the server skipped, and distances in words.
import { describe, expect, it } from 'vitest';
import { setLanguageChoice } from '../i18n/index.ts';
import { STATIONS } from '../test/fixtures.ts';
import { distanceM, formatDistance, nearestStation, nearestStops } from './location.ts';

/**
 * A few metres west of Schiedam Centrum's platforms; the flagged "Onbekend" area is nearer, and
 * the bus stop Schiedam, Broersvest nearer still.
 */
const BESIDE_SCHIEDAM = { lat: 51.9215, lon: 4.40895 };

describe('the nearest station', () => {
  it('measures along the earth', () => {
    // Utrecht Centraal to Amsterdam Centraal: about 35 km as the crow flies.
    const d = distanceM({ lat: 52.08944, lon: 5.11028 }, { lat: 52.37889, lon: 4.90056 });
    expect(d).toBeGreaterThan(34_000);
    expect(d).toBeLessThan(36_000);
    expect(distanceM(BESIDE_SCHIEDAM, BESIDE_SCHIEDAM)).toBe(0);
  });

  it('skips flagged stations and stations without a position', () => {
    const onbekend = STATIONS.find((s) => s.name === 'Onbekend');
    expect(onbekend?.nearestExcluded).toBe(true);
    const found = nearestStation(STATIONS, BESIDE_SCHIEDAM, true);
    expect(found?.station.name).toBe('Schiedam Centrum');
    expect(found?.distanceM).toBeLessThan(50);
    expect(nearestStation(STATIONS, { lat: 52.0899, lon: 5.1109 })?.station.name).toBe(
      'Utrecht Centraal',
    );
    const noPositions = STATIONS.map((s) => ({ ...s, lat: null, lon: null }));
    expect(nearestStation(noPositions, BESIDE_SCHIEDAM)).toBeNull();
    expect(nearestStops(noPositions, BESIDE_SCHIEDAM)).toBeNull();
  });

  it('finds the nearest stop of any mode, and the nearest train station when that is another', () => {
    const near = nearestStops(STATIONS, BESIDE_SCHIEDAM);
    expect(near?.stop.station.name).toBe('Schiedam, Broersvest');
    expect(near?.stop.distanceM).toBeLessThan(10);
    expect(near?.station?.station.name).toBe('Schiedam Centrum');
    // Beside Utrecht Centraal the nearest stop is the station itself: nothing else to offer.
    const utrecht = nearestStops(STATIONS, { lat: 52.0899, lon: 5.1109 });
    expect(utrecht?.stop.station.name).toBe('Utrecht Centraal');
    expect(utrecht?.station).toBeNull();
    // Without a train station that has a position, only the stop.
    const busOnly = STATIONS.filter((s) => !s.modes.includes('rail'));
    expect(nearestStops(busOnly, BESIDE_SCHIEDAM)?.station).toBeNull();
    expect(nearestStation(busOnly, BESIDE_SCHIEDAM, true)).toBeNull();
  });

  it('writes distances for people', () => {
    expect(formatDistance(3)).toBe('10 m');
    expect(formatDistance(347)).toBe('350 m');
    expect(formatDistance(2440)).toBe('2.4 km');
    setLanguageChoice('nl');
    expect(formatDistance(2440)).toBe('2,4 km');
  });
});
