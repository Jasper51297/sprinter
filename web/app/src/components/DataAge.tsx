/**
 * The header line: whether the app can reach your Sprinter server, how old the server's data
 * is, and the live data it used last ("Live: 40 s old") or why it used planned times.
 */
import type { DatasetStatus } from '@sprinter/contracts';
import type { Epoch } from '../engine/api.ts';
import { OFFLINE_TEXT } from '../engine/http.ts';
import { realtimeHeaderText } from '../domain/realtime.ts';
import { formatAge } from '../domain/time.ts';
import { useOnline } from '../online.ts';
import type { AppValue } from '../state.tsx';

export const NOT_CONNECTED_TEXT = 'Not connected: enter your device token in Settings.';

/** Age on the server's clock when it answered, plus the time since (`elapsedS`). */
function describe(name: string, d: DatasetStatus, elapsedS: number): string {
  if (d.source === 'missing') {
    return `${name}: none`;
  }
  return d.ageS === null ? `${name}: age unknown` : `${name}: ${formatAge(d.ageS + elapsedS)}`;
}

export function DataAge(props: { readonly app: AppValue; readonly now: Epoch }) {
  const { app, now } = props;
  const online = useOnline();
  const { status, statusAt, error, loading } = app.server;
  const problem = (text: string) => (
    <p className="data-age problem" role="status" data-testid="connection">
      {text}
    </p>
  );
  if (!online) {
    return problem(OFFLINE_TEXT);
  }
  if (app.token === null) {
    return problem(NOT_CONNECTED_TEXT);
  }
  if (error !== null) {
    return problem(error);
  }
  if (status === null || statusAt === null) {
    return (
      <p className="data-age" role="status">
        {loading ? 'Connecting to your Sprinter server…' : 'Not connected yet.'}
      </p>
    );
  }
  const elapsed = Math.max(0, now - statusAt);
  const maps = status.stations.source === 'missing' ? 'none' : 'loaded';
  return (
    <p className="data-age">
      {describe('Timetable', status.timetable, elapsed)} ·{' '}
      {describe('Delays', status.delays, elapsed)} · Station maps: {maps} ·{' '}
      <span data-testid="live-status">
        {app.live === null
          ? 'Live: unknown'
          : realtimeHeaderText(app.live.realtime, now - app.live.at)}
      </span>
    </p>
  );
}
