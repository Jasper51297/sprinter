/**
 * The header line: whether the app can reach your Sprinter server, how old the server's data
 * is, and the live data it used last ("Live: 40 s old") or why it used planned times.
 */
import type { DatasetStatus } from '@sprinter/contracts';
import type { Epoch } from '../engine/api.ts';
import { offlineText } from '../engine/http.ts';
import { realtimeHeaderText } from '../domain/realtime.ts';
import { formatAge } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import { useOnline } from '../online.ts';
import type { AppValue } from '../state.tsx';

/** Age on the server's clock when it answered, plus the time since (`elapsedS`). */
function describe(name: string, d: DatasetStatus, elapsedS: number): string {
  if (d.source === 'missing') {
    return t('header.datasetNone', { name });
  }
  return d.ageS === null
    ? t('header.datasetAgeUnknown', { name })
    : t('header.dataset', { name, age: formatAge(d.ageS + elapsedS) });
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
    return problem(offlineText());
  }
  if (error !== null) {
    return problem(error);
  }
  if (status === null || statusAt === null) {
    return (
      <p className="data-age" role="status">
        {loading ? t('header.connecting') : t('header.notConnected')}
      </p>
    );
  }
  const elapsed = Math.max(0, now - statusAt);
  const maps = status.stations.source === 'missing' ? t('header.mapsNone') : t('header.mapsLoaded');
  return (
    <p className="data-age">
      {describe(t('header.timetable'), status.timetable, elapsed)} ·{' '}
      {describe(t('header.delays'), status.delays, elapsed)} · {t('header.maps', { state: maps })} ·{' '}
      <span data-testid="live-status">
        {app.live === null
          ? t('header.liveUnknown')
          : realtimeHeaderText(app.live.realtime, now - app.live.at)}
      </span>
    </p>
  );
}
