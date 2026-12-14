/**
 * The first-run walkthrough: three short steps in a modal dialog, shown once per account (the
 * account's `onboarded` setting) and again from Settings.
 *
 * 1. What a bet is: slack, chance and the fallback; never a promise, a Sprinter estimate.
 * 2. Live mode: the big word at the change (GO, TIGHT, NO-GO in the active language) and the
 *    train to take instead.
 * 3. The mobility profile: the profile chips, which change the account's active profile at once.
 *
 * "Skip" (on every step, and Escape) and "Done" call `onFinish`; the app then stores that the
 * walkthrough was seen. Focus starts on Next and stays inside the dialog while it is open
 * (`dialog.ts`); another step moves focus to its heading, and the step counter is announced.
 */
import { useEffect, useRef, useState } from 'react';
import { t } from '../i18n/index.ts';
import { Trans } from '../i18n/react.tsx';
import { useApp } from '../state.tsx';
import { useDialogFocus } from './dialog.ts';
import { ProfileChips } from './ProfileChips.tsx';

const STEPS = ['bet', 'live', 'profile'] as const;

function StepBody(props: { readonly step: (typeof STEPS)[number] }) {
  const app = useApp();
  switch (props.step) {
    case 'bet':
      return (
        <>
          <p>{t('intro.bet.text')}</p>
          <ul>
            <li>{t('intro.bet.slack')}</li>
            <li>{t('intro.bet.chance')}</li>
            <li>{t('intro.bet.fallback')}</li>
          </ul>
          <p>{t('intro.bet.honest')}</p>
        </>
      );
    case 'live':
      return (
        <>
          <p>
            <Trans
              k="intro.live.text"
              params={{
                go: <strong>{t('live.verdict.go')}</strong>,
                tight: <strong>{t('live.verdict.tight')}</strong>,
                nogo: <strong>{t('live.verdict.nogo')}</strong>,
              }}
            />
          </p>
          <p>{t('intro.live.open')}</p>
        </>
      );
    case 'profile':
      return (
        <>
          <p>{t('intro.profile.text')}</p>
          <ProfileChips
            profiles={app.profiles}
            value={app.activeProfileId}
            onChange={(id) => void app.setActiveProfile(id)}
            name="intro-profile"
          />
          {app.profilesError !== null && (
            <p className="error" role="alert">
              {app.profilesError}
            </p>
          )}
        </>
      );
  }
}

const TITLE = {
  bet: 'intro.bet.title',
  live: 'intro.live.title',
  profile: 'intro.profile.title',
} as const;

export function Walkthrough(props: { readonly onFinish: () => void }) {
  const [index, setIndex] = useState(0);
  const dialog = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const shownStep = useRef(index);
  const onKeyDown = useDialogFocus(dialog, { initial: primary, onEscape: props.onFinish });
  const step = STEPS[index] ?? 'bet';
  const last = index === STEPS.length - 1;

  // Another step: its heading takes focus, so it is read out.
  useEffect(() => {
    if (shownStep.current !== index) {
      shownStep.current = index;
      heading.current?.focus();
    }
  }, [index]);

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialog}
        className="dialog walkthrough"
        role="dialog"
        aria-modal="true"
        aria-labelledby="intro-title"
        aria-describedby="intro-step-title"
        onKeyDown={onKeyDown}
      >
        <div className="walkthrough-top">
          <h2 id="intro-title">{t('intro.title')}</h2>
          <button type="button" className="button subtle" onClick={props.onFinish}>
            {t('intro.skip')}
          </button>
        </div>
        <p className="sub walkthrough-step" aria-live="polite">
          {t('intro.step', { n: index + 1, total: STEPS.length })}
        </p>
        <h3 id="intro-step-title" ref={heading} tabIndex={-1}>
          {t(TITLE[step])}
        </h3>
        <StepBody step={step} />
        <div className="actions walkthrough-actions">
          {index > 0 && (
            <button
              type="button"
              className="button subtle"
              onClick={() => setIndex((i) => Math.max(0, i - 1))}
            >
              {t('intro.back')}
            </button>
          )}
          {last ? (
            <button ref={primary} type="button" className="button primary" onClick={props.onFinish}>
              {t('intro.done')}
            </button>
          ) : (
            <button
              ref={primary}
              type="button"
              className="button primary"
              onClick={() => setIndex((i) => Math.min(STEPS.length - 1, i + 1))}
            >
              {t('intro.next')}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
