/**
 * Log how a transfer went in two taps: "Log outcome", then Room / Just / Missed.
 * Seconds to spare can be added afterwards (optional). Stored on this phone only.
 */
import type { Outcome } from '@sprinter/contracts';
import type { ProfileId, TransferLeg } from '@sprinter/engine';
import { useState, type FormEvent } from 'react';
import type { SearchLookup } from '../engine/api.ts';
import {
  buildOutcomeRecord,
  OUTCOME_LABEL,
  OUTCOMES,
  parseSpare,
  type StoredOutcome,
} from '../domain/outcome.ts';
import { useApp } from '../state.tsx';

export function OutcomeLogger(props: {
  readonly leg: TransferLeg;
  readonly lookup: SearchLookup;
  readonly profileId: ProfileId;
}) {
  const app = useApp();
  const [phase, setPhase] = useState<'idle' | 'choose' | 'saved'>('idle');
  const [saved, setSaved] = useState<StoredOutcome | null>(null);
  const [spare, setSpare] = useState('');
  const [message, setMessage] = useState<string | null>(null);

  const log = async (outcome: Outcome): Promise<void> => {
    const built = buildOutcomeRecord({
      id: crypto.randomUUID(),
      at: app.now(),
      leg: props.leg,
      lookup: props.lookup,
      profileId: props.profileId,
      outcome,
    });
    if (built === null) {
      setMessage('This transfer could not be logged.');
      return;
    }
    await app.store.addOutcome(built);
    setSaved(built);
    setSpare('');
    setPhase('saved');
    setMessage(`Logged: ${OUTCOME_LABEL[outcome]}.`);
  };

  const saveSpare = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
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
    await app.store.setSpare(saved.record.id, value);
    setMessage(value === null ? 'Seconds cleared.' : `Saved: ${value} s.`);
  };

  const undo = async (): Promise<void> => {
    if (saved !== null) {
      await app.store.deleteOutcome(saved.record.id);
    }
    setSaved(null);
    setPhase('idle');
    setMessage('Outcome removed.');
  };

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
          <button type="submit" className="button">
            Save seconds
          </button>
          <button type="button" className="button subtle" onClick={() => void undo()}>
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
