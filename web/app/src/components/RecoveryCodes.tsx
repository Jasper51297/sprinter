/**
 * Recovery codes, shown once. They are kept only in memory while shown: never stored on the
 * phone and never shown again (the server keeps only their hashes).
 */
import { useState } from 'react';

export function RecoveryCodes(props: {
  readonly codes: readonly string[];
  readonly onSaved: () => void;
  /** At sign-up or the claim: the account was just created. */
  readonly first?: boolean;
}) {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(props.codes.join('\n'));
      setCopied('Copied. Paste them somewhere safe, then clear your clipboard.');
    } catch {
      setCopied('Copying is not allowed here: write the codes down instead.');
    }
  };
  return (
    <section className="screen recovery-codes" aria-labelledby="codes-title">
      <h2 id="codes-title">
        {props.first === true ? 'Your account is ready' : 'New recovery codes'}
      </h2>
      <p>
        Keep these recovery codes somewhere safe, away from this phone (a password manager, or on
        paper). If you lose your passkeys, one code and your username let you add a new passkey.
        Each code works once. They are shown only now.
      </p>
      {props.first !== true && <p className="note">Your earlier recovery codes no longer work.</p>}
      <ol className="codes" aria-label="Recovery codes">
        {props.codes.map((c) => (
          <li key={c}>
            <code>{c}</code>
          </li>
        ))}
      </ol>
      <div className="actions">
        <button type="button" className="button subtle" onClick={() => void copy()}>
          Copy codes
        </button>
        <button type="button" className="button primary" onClick={props.onSaved}>
          I saved them
        </button>
      </div>
      {copied !== null && (
        <p className="sub" role="status">
          {copied}
        </p>
      )}
    </section>
  );
}
