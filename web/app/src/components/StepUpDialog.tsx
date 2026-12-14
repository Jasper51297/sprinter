/**
 * The step-up dialog: a request needs a fresh passkey check (admin actions, adding or removing
 * a passkey, new recovery codes, deleting the account). It names the waiting action or actions.
 * The tap on "Confirm with passkey" starts the browser's passkey dialog; afterwards the waiting
 * requests go on. "Cancel" (or Escape) ends them with a message instead. Focus stays inside the
 * dialog while it is open and returns where it was afterwards (`dialog.ts`).
 */
import { useRef, useState } from 'react';
import { stepUpActionText } from '../auth.tsx';
import { failureText } from '../engine/http.ts';
import { t } from '../i18n/index.ts';
import { useDialogFocus } from './dialog.ts';

export function StepUpDialog(props: {
  /** The waiting actions: message keys (`auth.action.*`), or texts. */
  readonly actions: readonly string[];
  readonly confirm: () => Promise<void>;
  readonly onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const button = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const onKeyDown = useDialogFocus(dialog, {
    initial: button,
    onEscape: busy ? undefined : props.onCancel,
  });
  const confirm = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await props.confirm();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialog}
        className="dialog"
        role="dialog"
        onKeyDown={onKeyDown}
        aria-modal="true"
        aria-labelledby="step-up-title"
        aria-describedby="step-up-text"
      >
        <h2 id="step-up-title">{t('auth.stepUp.title')}</h2>
        <p id="step-up-text">
          {t('auth.stepUp.text', {
            actions: props.actions.map(stepUpActionText).join(t('auth.stepUp.and')),
          })}
        </p>
        {error !== null && (
          <p className="error" role="alert">
            {failureText(error)}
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
            {busy ? t('auth.stepUp.checking') : t('auth.stepUp.confirm')}
          </button>
          <button type="button" className="button subtle" disabled={busy} onClick={props.onCancel}>
            {t('auth.stepUp.cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
