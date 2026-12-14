/**
 * Log how a transfer went in two taps: "Log outcome", then Room / Just / Missed. The outcome is
 * stored on your Sprinter server; in live mode with what live data shows at that moment and how
 * old that data is. Seconds to spare can be added afterwards (optional), or the outcome undone.
 * When the server cannot be reached, nothing is stored and the screen says why, so you can try
 * again.
 */
import type {
  Outcome,
  ProfileId,
  SearchLookup,
  StoredOutcome,
  TransferLeg,
} from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import type { Epoch } from '../engine/api.ts';
import { ApiFailure, failureText } from '../engine/http.ts';
import type { LiveObservation } from '../domain/live.ts';
import {
  buildOutcomeRecord,
  outcomeLabel,
  OUTCOMES,
  parseSpare,
  SPARE_LIMIT_S,
} from '../domain/outcome.ts';
import { t } from '../i18n/index.ts';
import { useApp } from '../state.tsx';

export function OutcomeLogger(props: {
  readonly leg: TransferLeg;
  readonly lookup: SearchLookup;
  readonly profileId: ProfileId;
  /** In live mode: what live data shows now, recorded with the outcome and the data's age. */
  readonly live?: LiveObservation;
  /** When the inbound train arrives, as the search had it. */
  readonly inboundArrival: Epoch | null;
}) {
  const app = useApp();
  const [phase, setPhase] = useState<'idle' | 'choose' | 'saved'>('idle');
  const [saved, setSaved] = useState<StoredOutcome | null>(null);
  const [spare, setSpare] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (work: () => Promise<void>): Promise<void> => {
    setBusy(true);
    try {
      await work();
    } finally {
      setBusy(false);
    }
  };

  const log = (outcome: Outcome): Promise<void> =>
    run(async () => {
      const built = buildOutcomeRecord({
        id: crypto.randomUUID(),
        at: app.now(),
        leg: props.leg,
        lookup: props.lookup,
        profileId: props.profileId,
        outcome,
        live: props.live ?? null,
        inboundArrival: props.inboundArrival,
      });
      if (built === null) {
        setMessage(t('history.log.cannot'));
        return;
      }
      try {
        setSaved(await app.outcomes.add(built));
      } catch (err) {
        setMessage(t('history.log.notLogged', { error: failureText(err) }));
        return;
      }
      setSpare('');
      setPhase('saved');
      setMessage(t('history.log.logged', { outcome: outcomeLabel(outcome) }));
    });

  const saveSpare = (e: FormEvent): Promise<void> => {
    e.preventDefault();
    return run(async () => {
      if (saved === null) {
        return;
      }
      const parsed = parseSpare(spare);
      if (!parsed.ok) {
        setMessage(t('history.log.wholeSeconds', { max: SPARE_LIMIT_S }));
        return;
      }
      const abs = parsed.value === null ? null : Math.abs(parsed.value);
      const value = abs === null ? null : saved.record.outcome === 'missed' ? -abs : abs;
      try {
        setSaved(await app.outcomes.setSpare(saved.record.id, value));
      } catch (err) {
        setMessage(t('history.log.secondsNotSaved', { error: failureText(err) }));
        return;
      }
      setMessage(
        value === null
          ? t('history.log.secondsCleared')
          : t('history.log.secondsSaved', { s: value }),
      );
    });
  };

  const undo = (): Promise<void> =>
    run(async () => {
      if (saved !== null) {
        try {
          await app.outcomes.remove(saved.record.id);
        } catch (err) {
          if (!(err instanceof ApiFailure && err.kind === 'not-found')) {
            setMessage(t('history.log.notRemoved', { error: failureText(err) }));
            return;
          }
          // Already gone from the server: the outcome is removed either way.
        }
      }
      setSaved(null);
      setPhase('idle');
      setMessage(t('history.log.removed'));
    });

  return (
    <div className="outcome-logger">
      {phase === 'idle' && (
        <button type="button" className="button" onClick={() => setPhase('choose')}>
          {t('history.log.button')}
        </button>
      )}
      {phase === 'choose' && (
        <div role="group" aria-label={t('history.log.group')} className="outcome-choices">
          {OUTCOMES.map((o) => (
            <button
              key={o}
              type="button"
              className={`button outcome-${o}`}
              disabled={busy}
              onClick={() => void log(o)}
            >
              {outcomeLabel(o)}
            </button>
          ))}
          <button type="button" className="button subtle" onClick={() => setPhase('idle')}>
            {t('common.cancel')}
          </button>
        </div>
      )}
      {phase === 'saved' && saved !== null && (
        <form className="spare-form" onSubmit={(e) => void saveSpare(e)}>
          <label>
            {saved.record.outcome === 'missed' ? t('history.log.missedBy') : t('history.log.spare')}
            <input
              type="text"
              inputMode="numeric"
              pattern="[0-9]*"
              maxLength={3}
              value={spare}
              onChange={(e) => setSpare(e.target.value)}
            />
          </label>
          <button type="submit" className="button" disabled={busy}>
            {t('history.log.saveSeconds')}
          </button>
          <button
            type="button"
            className="button subtle"
            disabled={busy}
            onClick={() => void undo()}
          >
            {t('history.log.undo')}
          </button>
        </form>
      )}
      {message !== null && (
        <p className="outcome-message" role="status">
          {message}
        </p>
      )}
    </div>
  );
}
