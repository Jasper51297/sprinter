/** How old the data is. Always visible in the header (offline-first: you must know). */
import type { DataStatus, DatasetStatus } from '../engine/api.ts';
import type { Epoch } from '@sprinter/engine';
import { formatAge } from '../domain/time.ts';

function describe(name: string, d: DatasetStatus, now: Epoch): string {
  if (d.source === 'missing') {
    return `${name}: none`;
  }
  const age = d.builtAt === null ? 'age unknown' : formatAge(now - d.builtAt);
  return d.source === 'cache' ? `${name}: ${age} (offline copy)` : `${name}: ${age}`;
}

export function DataAge(props: { readonly status: DataStatus; readonly now: Epoch }) {
  const { status, now } = props;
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
      {describe('Stations', status.stations, now)}
    </p>
  );
}
