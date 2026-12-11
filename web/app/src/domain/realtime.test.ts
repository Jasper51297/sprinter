import { describe, expect, it } from 'vitest';
import type { RealtimeStatus } from '../engine/api.ts';
import { formatLiveAge, plannedText, realtimeHeaderText, realtimeResultText } from './realtime.ts';

const NOW = 1_797_000_000;
const live = (ageS: number, notRefreshed: 'offline' | null = null): RealtimeStatus => ({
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

  it('says why a search used planned times only', () => {
    expect(plannedText('offline')).toBe('Planned times only (offline)');
    expect(plannedText('unavailable')).toBe('Planned times only (live data unavailable)');
    expect(plannedText('timeout')).toBe('Planned times only (live data took too long)');
    expect(plannedText('mismatch')).toBe('Planned times only (live data is for another timetable)');
    expect(plannedText('stale')).toBe('Planned times only (live data too old)');
    expect(plannedText('refused')).toBe('Planned times only (device token refused)');
    expect(plannedText('no-token')).toBe('Planned times only (no device token)');
    expect(plannedText('demo')).toBe('Planned times only (demo data)');
    expect(plannedText('not-requested')).toBe('Planned times only');
  });

  it('header: the live data the app holds now, its age growing until the next search', () => {
    expect(realtimeHeaderText(null, NOW)).toBe('Live: not checked yet');
    expect(realtimeHeaderText(live(40), NOW)).toBe('Live: 40 s old');
    expect(realtimeHeaderText(live(40), NOW + 140)).toBe('Live: 3 min old');
    expect(realtimeHeaderText(live(150, 'offline'), NOW)).toBe(
      'Live: 2 min old, not refreshed (offline)',
    );
    expect(realtimeHeaderText({ kind: 'planned', reason: 'offline' }, NOW)).toBe(
      'Planned times only (offline)',
    );
    expect(realtimeHeaderText({ kind: 'planned', reason: 'unavailable' }, NOW)).toBe(
      'Planned times only (live data unavailable)',
    );
  });

  it('results: whether delays were applied to this search', () => {
    expect(realtimeResultText(live(40))).toBe(
      'Live delays applied: times include delays, cancellations and platform changes known ' +
        'when you searched (live data 40 s old).',
    );
    expect(realtimeResultText(live(150, 'offline'))).toBe(
      'Live delays applied: times include delays, cancellations and platform changes known ' +
        'when you searched (live data 2 min old). It could not be refreshed (offline).',
    );
    expect(realtimeResultText({ kind: 'planned', reason: 'offline' })).toBe(
      'Planned times only (offline): delays, cancellations and platform changes are not included.',
    );
  });
});
