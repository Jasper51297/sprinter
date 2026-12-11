/**
 * How old the data is. Always visible in the header (offline-first: you must know), including
 * whether the latest search had live delays ("Live: 40 s old") or planned times only.
 */
import type { DataStatus, DatasetStatus, RealtimeStatus } from '../engine/api.ts';
import type { Epoch } from '@sprinter/engine';
import { realtimeHeaderText } from '../domain/realtime.ts';
import { formatAge } from '../domain/time.ts';

function describe(name: string, d: DatasetStatus, now: Epoch): string {
  if (d.source === 'missing') {
    return `${name}: none`;
  }
  const age = d.builtAt === null ? 'age unknown' : formatAge(now - d.builtAt);
  return d.source === 'cache' ? `${name}: ${age} (offline copy)` : `${name}: ${age}`;
}

export function DataAge(props: {
  readonly status: DataStatus;
  readonly realtime: RealtimeStatus | null;
  readonly now: Epoch;
}) {
  const { status, realtime, now } = props;
  if (status.demo) {
    return (
      <p className="data-age demo" role="note">
        <strong>Demo data</strong> (FakeEngine): not a real timetable.
      </p>
    );
  }
  return (
    <p className="data-age">
      {describe('Timetable', status.timetable, now)} · {describe('Delays', status.delays, now)} ·{' '}
      {describe('Stations', status.stations, now)} ·{' '}
      <span data-testid="live-status">{realtimeHeaderText(realtime, now)}</span>
    </p>
  );
}
