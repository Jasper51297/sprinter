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
import { buildOutcomeRecord, OUTCOME_LABEL, OUTCOMES, parseSpare } from '../domain/outcome.ts';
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
        setMessage('This transfer could not be logged.');
        return;
      }
      try {
        setSaved(await app.outcomes.add(built));
      } catch (err) {
        setMessage(`Not logged: ${failureText(err)}`);
        return;
      }
      setSpare('');
      setPhase('saved');
      setMessage(`Logged: ${OUTCOME_LABEL[outcome]}.`);
    });

  const saveSpare = (e: FormEvent): Promise<void> => {
    e.preventDefault();
    return run(async () => {
      if (saved === null) {
        return;
      }
      const parsed = parseSpare(spare);
      if (!parsed.ok) {
        setMessage('Enter whole seconds, up to 600.');
        return;
      }
      const abs = parsed.value === null ? null : Math.abs(parsed.value);
      const value = abs === null ? null : saved.record.outcome === 'missed' ? -abs : abs;
      try {
        setSaved(await app.outcomes.setSpare(saved.record.id, value));
      } catch (err) {
        setMessage(`Seconds not saved: ${failureText(err)}`);
        return;
      }
      setMessage(value === null ? 'Seconds cleared.' : `Saved: ${value} s.`);
    });
  };

  const undo = (): Promise<void> =>
    run(async () => {
      if (saved !== null) {
        try {
          await app.outcomes.remove(saved.record.id);
        } catch (err) {
          if (!(err instanceof ApiFailure && err.kind === 'not-found')) {
            setMessage(`Not removed: ${failureText(err)}`);
            return;
          }
          // Already gone from the server: the outcome is removed either way.
        }
      }
      setSaved(null);
      setPhase('idle');
      setMessage('Outcome removed.');
    });

  return (
    <div className="outcome-logger">
      {phase === 'idle' && (
        <button type="button" className="button" onClick={() => setPhase('choose')}>
          Log outcome
        </button>
      )}
      {phase === 'choose' && (
        <div role="group" aria-label="How did the transfer go?" className="outcome-choices">
          {OUTCOMES.map((o) => (
            <button
              key={o}
              type="button"
              className={`button outcome-${o}`}
              disabled={busy}
              onClick={() => void log(o)}
            >
              {OUTCOME_LABEL[o]}
            </button>
          ))}
          <button type="button" className="button subtle" onClick={() => setPhase('idle')}>
            Cancel
          </button>
        </div>
      )}
      {phase === 'saved' && saved !== null && (
        <form className="spare-form" onSubmit={(e) => void saveSpare(e)}>
          <label>
            {saved.record.outcome === 'missed'
              ? 'Missed by how many seconds? (optional)'
              : 'Seconds to spare? (optional)'}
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
            Save seconds
          </button>
          <button
            type="button"
            className="button subtle"
            disabled={busy}
            onClick={() => void undo()}
          >
            Undo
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
