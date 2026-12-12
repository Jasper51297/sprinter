import { describe, expect, it } from 'vitest';
import type { BaselineRecording } from '@sprinter/contracts';
import type { Engine, Itinerary } from '@sprinter/engine';
import { network } from '@sprinter/engine/testing';
import { compareRecording, describeKey, formatBaseline, itineraryKey } from './baseline.ts';

const net = network()
  .station('a', 'A', ['1'])
  .station('b', 'B', ['1'])
  .trip('IC 1', [
    ['a', '1', '08:00'],
    ['b', '1', '08:30'],
  ])
  .build();
const T = net.time;

function ride(train: string | null, mode: 'rail' | 'metro' = 'rail') {
  return { kind: 'ride', trainNumber: train, mode };
}
function itinerary(dep: string, arr: string, legs: unknown[]): Itinerary {
  return { departure: T(dep), arrival: T(arr), legs } as unknown as Itinerary;
}
function engineReturning(baseline: Itinerary[]): Engine {
  return {
    search: () => ({ baseline, aggressive: [], diagnostics: { runs: 1, rounds: 1, labels: 1 } }),
    fallbackFrom: () => null,
    explainTransfer: () => ({ kind: 'not-implemented' }),
  };
}
function recording(its: { dep: string; arr: string; trains: string[] }[]): BaselineRecording {
  return {
    format_version: 1,
    source: 'ns-trips-v3',
    recorded_at: 0,
    fixture: 'fx',
    from_station: 'A',
    to_station: 'b',
    query_time: T('08:00'),
    itineraries: its.map((i) => ({
      departure: T(i.dep),
      arrival: T(i.arr),
      train_numbers: i.trains,
      transfers: i.trains.length - 1,
    })),
  };
}

describe('compareRecording', () => {
  const rec = recording([
    { dep: '08:00', arr: '08:30', trains: ['1'] },
    { dep: '08:30', arr: '09:00', trains: ['3'] },
  ]);

  it('agrees when the sets are equal', () => {
    const engine = engineReturning([
      itinerary('08:00', '08:30', [ride('1')]),
      itinerary('08:30', '09:00', [ride('3')]),
    ]);
    expect(compareRecording('f', rec, net.snapshot, engine)).toMatchObject({
      agree: true,
      missing: [],
      extra: [],
    });
  });

  it('tolerates one difference but not two', () => {
    const one = engineReturning([itinerary('08:00', '08:30', [ride('1')])]);
    expect(compareRecording('f', rec, net.snapshot, one).agree).toBe(true);
    const two = engineReturning([itinerary('08:00', '08:31', [ride('1')])]);
    const r = compareRecording('f', rec, net.snapshot, two);
    expect(r.agree).toBe(false);
    expect(r.missing).toHaveLength(2);
    expect(r.extra).toEqual([itineraryKey(T('08:00'), T('08:31'), ['1'])]);
    expect(r).toMatchObject({ nsFaster: true, oursFaster: false });
  });

  it('treats the same journey under another train number as equal (combined trains)', () => {
    const engine = engineReturning([
      itinerary('08:00', '08:30', [ride('1')]),
      itinerary('08:30', '09:00', [ride('28503')]),
    ]);
    expect(compareRecording('f', rec, net.snapshot, engine)).toMatchObject({
      agree: true,
      missing: [],
    });
  });

  it('flags when we are faster than NS (a change NS refuses)', () => {
    const engine = engineReturning([
      itinerary('08:30', '08:50', [ride('3')]),
      itinerary('08:00', '08:30', [ride('1')]),
    ]);
    const r = compareRecording('f', rec, net.snapshot, engine);
    expect(r).toMatchObject({ oursFaster: true, nsFaster: false });
  });

  it('ignores our itineraries outside the NS window or using metro', () => {
    const engine = engineReturning([
      itinerary('08:00', '08:30', [ride('1')]),
      itinerary('08:30', '09:00', [ride('3')]),
      itinerary('09:30', '10:00', [ride('5')]),
      itinerary('08:10', '08:40', [ride(null, 'metro')]),
    ]);
    expect(compareRecording('f', rec, net.snapshot, engine).agree).toBe(true);
  });

  it('reports unknown stations and empty NS answers', () => {
    const engine = engineReturning([]);
    expect(compareRecording('f', { ...rec, from_station: 'zz' }, net.snapshot, engine).detail).toBe(
      'station not in snapshot',
    );
    expect(compareRecording('f', { ...rec, itineraries: [] }, net.snapshot, engine).detail).toBe(
      'NS returned no itineraries',
    );
  });
});

const SAME = {
  agree: false,
  nsFaster: false,
  oursFaster: false,
  tolerance: 1,
  missing: [] as string[],
  extra: [] as string[],
  detail: null,
};

describe('formatting', () => {
  const hhmm = (e: number) => String(e);
  it('summarises and lists differences', () => {
    const text = formatBaseline(
      [
        { ...SAME, file: 'ok.json', agree: true },
        {
          ...SAME,
          file: 'bad.json',
          nsFaster: true,
          missing: ['1|2|10>20'],
          extra: ['3|4|30'],
        },
        {
          ...SAME,
          file: 'gone.json',
          missing: [],
          extra: [],
          detail: 'station not in snapshot',
        },
      ],
      hhmm,
    );
    expect(text).toContain(
      '3 NS recordings: 1 agree (at most 1 unmatched itinerary; matched by departure, arrival ' +
        'and number of rides), 2 differ',
    );
    expect(
      formatBaseline(
        [
          { ...SAME, file: 'a.json', tolerance: 0 },
          { ...SAME, file: 'b.json', tolerance: 2 },
        ],
        hhmm,
      ),
    ).toContain(
      '(at most 0 or 2 unmatched itineraries; matched by departure, arrival and number of rides)',
    );
    expect(text).toContain('bad.json: NS FASTER; NS only 1→2 10>20; ours only 3→4 30');
    expect(text).toContain('0 where we accept a change NS refuses');
    expect(text).toContain('gone.json: station not in snapshot');
    expect(formatBaseline([], hhmm)).toContain('skipped');
    expect(describeKey('1|2|', hhmm)).toBe('1→2 ');
  });
});
