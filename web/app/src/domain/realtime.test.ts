import { describe, expect, it } from 'vitest';
import type { RealtimeStatus } from '../engine/api.ts';
import { formatLiveAge, plannedText, realtimeHeaderText, realtimeResultText } from './realtime.ts';

const NOW = 1_797_000_000;
const live = (ageS: number, notRefreshed: 'unavailable' | null = null): RealtimeStatus => ({
  kind: 'live',
  asOf: NOW - ageS,
  ageS,
  notRefreshed,
});

describe('realtime status texts', () => {
  it('formats the live age in seconds under a minute, else in minutes', () => {
    expect(formatLiveAge(0)).toBe('0 s old');
    expect(formatLiveAge(40)).toBe('40 s old');
    expect(formatLiveAge(-5)).toBe('0 s old');
    expect(formatLiveAge(60)).toBe('1 min old');
    expect(formatLiveAge(185)).toBe('3 min old');
  });

  it("says why the server used planned times only (the server's three reasons)", () => {
    expect(plannedText('unavailable')).toBe('Planned times only (live data unavailable)');
    expect(plannedText('mismatch')).toBe('Planned times only (live data is for another timetable)');
    expect(plannedText('stale')).toBe('Planned times only (live data too old)');
    // A reason a newer server might add still says planned times only.
    expect(plannedText('lunar' as 'stale')).toBe('Planned times only');
  });

  it('header: the age at the answer plus the time since, never the phone clock vs the server', () => {
    expect(realtimeHeaderText(live(40), 0)).toBe('Live: 40 s old');
    expect(realtimeHeaderText(live(40), 140)).toBe('Live: 3 min old');
    expect(realtimeHeaderText(live(40), -30)).toBe('Live: 40 s old');
    expect(realtimeHeaderText(live(150, 'unavailable'), 0)).toBe(
      'Live: 2 min old, not refreshed (live data unavailable)',
    );
    expect(realtimeHeaderText({ kind: 'planned', reason: 'stale' }, 0)).toBe(
      'Planned times only (live data too old)',
    );
  });

  it('results: whether the server applied delays to this search', () => {
    expect(realtimeResultText(live(40))).toBe(
      'Live delays applied: times include delays, cancellations and platform changes known ' +
        'to your server when you searched (live data 40 s old).',
    );
    expect(realtimeResultText(live(150, 'unavailable'))).toBe(
      'Live delays applied: times include delays, cancellations and platform changes known ' +
        'to your server when you searched (live data 2 min old). The server could not refresh ' +
        'it (live data unavailable).',
    );
    expect(realtimeResultText({ kind: 'planned', reason: 'mismatch' })).toBe(
      'Planned times only (live data is for another timetable): delays, cancellations and ' +
        'platform changes are not included.',
    );
  });
});
