/**
 * The step-up dialog: a request needs a fresh passkey check (admin actions, adding or removing
 * a passkey, new recovery codes, deleting the account). It names the waiting action or actions.
 * The tap on "Confirm with passkey" starts the browser's passkey dialog; afterwards the waiting
 * requests go on. "Cancel" ends them with a message instead.
 */
import { useEffect, useRef, useState } from 'react';
import { failureText } from '../engine/http.ts';

export function StepUpDialog(props: {
  readonly actions: readonly string[];
  readonly confirm: () => Promise<void>;
  readonly onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    button.current?.focus();
  }, []);
  const confirm = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await props.confirm();
    } catch (e) {
      setError(failureText(e));
      setBusy(false);
    }
  };
  return (
    <div className="dialog-backdrop">
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="step-up-title"
        aria-describedby="step-up-text"
      >
        <h2 id="step-up-title">Confirm it is you</h2>
        <p id="step-up-text">
          To {props.actions.join(', and to ')}, Sprinter needs a fresh check with your passkey. It
          stays valid for 5 minutes.
        </p>
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button
            ref={button}
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void confirm()}
          >
            {busy ? 'Checking…' : 'Confirm with passkey'}
          </button>
          <button type="button" className="button subtle" disabled={busy} onClick={props.onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
