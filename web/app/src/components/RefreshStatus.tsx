/**
 * How fresh the shown answer is and whether it refreshes by itself ("Updated 12 s ago. It
 * updates by itself every minute while this screen is open."), with the Refresh button and why
 * the latest refresh failed (`live/auto-refresh.ts`).
 */
import type { Epoch } from '../engine/api.ts';
import { ApiFailure, failureText } from '../engine/http.ts';
import { formatDuration } from '../domain/time.ts';
import { t } from '../i18n/index.ts';
import type { AutoRefresh } from '../live/auto-refresh.ts';

/** '12 s', '3 min', '1 h 05 min': how long ago, rounded down to whole minutes from 1 min. */
function ageText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) {
    return t('time.seconds', { n: s });
  }
  const minutes = Math.floor(s / 60);
  return minutes < 60 ? t('time.minutes', { n: minutes }) : formatDuration(minutes * 60);
}

export function RefreshStatus(props: {
  readonly auto: AutoRefresh;
  readonly answeredAt: Epoch | null;
  readonly now: Epoch;
  /** False for an answer without options: there is nothing to keep up to date. */
  readonly hasOptions?: boolean;
}) {
  const { auto, answeredAt, now } = props;
  const failure = auto.failure;
  return (
    <div className="refresh-status">
      <p className="sub" data-testid="updated">
        {answeredAt !== null && t('results.updatedAgo', { age: ageText(now - answeredAt) })}{' '}
        {props.hasOptions === false
          ? null
          : auto.running
            ? t('results.autoOn')
            : auto.stopped
              ? t('results.autoStopped')
              : t('results.autoOff')}
      </p>
      <button
        type="button"
        className="button subtle"
        disabled={auto.refreshing}
        onClick={() => void auto.refreshNow()}
      >
        {auto.refreshing ? t('results.refreshing') : t('results.refresh')}
      </button>
      {failure !== null && (
        <p className="error" role="alert">
          {auto.running && failure instanceof ApiFailure
            ? t('results.autoPaused', { reason: failureText(failure) })
            : t('results.refreshFailed', { reason: failureText(failure) })}
        </p>
      )}
    </div>
  );
}
