/**
 * What a search that takes a while says: once it has run for `SLOW_SEARCH_MS`, that searching
 * with buses can take a few seconds. The status line is always in place (empty until then), so
 * screen readers announce the text when it appears.
 */
import { useEffect, useState } from 'react';
import { t } from '../i18n/index.ts';

/** How long a search runs before the note appears. */
export const SLOW_SEARCH_MS = 1500;

export function SlowSearchNote(props: { readonly busy: boolean }) {
  const { busy } = props;
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!busy) {
      return undefined;
    }
    const timer = setTimeout(() => setSlow(true), SLOW_SEARCH_MS);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [busy]);
  return (
    <p className="sub slow-note" role="status">
      {busy && slow ? t('search.slow') : ''}
    </p>
  );
}
