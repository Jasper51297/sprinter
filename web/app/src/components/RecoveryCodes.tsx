/**
 * Recovery codes, shown once. They are kept only in memory while shown: never stored on the
 * phone and never shown again (the server keeps only their hashes).
 */
import { useState } from 'react';
import { t } from '../i18n/index.ts';

export function RecoveryCodes(props: {
  readonly codes: readonly string[];
  readonly onSaved: () => void;
  /** At sign-up or the claim: the account was just created. */
  readonly first?: boolean;
}) {
  const [copied, setCopied] = useState<'copied' | 'refused' | null>(null);
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(props.codes.join('\n'));
      setCopied('copied');
    } catch {
      setCopied('refused');
    }
  };
  return (
    <section className="screen recovery-codes" aria-labelledby="codes-title">
      <h2 id="codes-title">
        {props.first === true ? t('auth.codes.ready') : t('auth.codes.newTitle')}
      </h2>
      <p>{t('auth.codes.intro')}</p>
      {props.first !== true && <p className="note">{t('auth.codes.earlierVoid')}</p>}
      <ol className="codes" aria-label={t('auth.codes.list')}>
        {props.codes.map((c) => (
          <li key={c}>
            <code>{c}</code>
          </li>
        ))}
      </ol>
      <div className="actions">
        <button type="button" className="button subtle" onClick={() => void copy()}>
          {t('auth.codes.copy')}
        </button>
        <button type="button" className="button primary" onClick={props.onSaved}>
          {t('auth.codes.saved')}
        </button>
      </div>
      {copied !== null && (
        <p className="sub" role="status">
          {copied === 'copied' ? t('auth.codes.copied') : t('auth.codes.copyRefused')}
        </p>
      )}
    </section>
  );
}
