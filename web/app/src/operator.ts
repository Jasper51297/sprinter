/**
 * Who runs this Sprinter server, for the privacy notice (`screens/PrivacyScreen.tsx`).
 *
 * The operator fills these in before deploying, then rebuilds the app. Each field is one text
 * for both languages (a name, an e-mail address) or a text per language (`{ en, nl }`), which
 * the notice shows in the active language (`operatorText`). Until then the notice shows the
 * placeholders in square brackets, so an unfinished notice is easy to see. Nothing here is
 * secret: it is shown to everyone who opens the app.
 */
import { getLocale } from './i18n/index.ts';

/** One text for every language, or one per language. */
export type OperatorText = string | { readonly en: string; readonly nl: string };

export const OPERATOR: {
  /** The person or organisation responsible for this server and its data. */
  readonly name: OperatorText;
  /** How people reach the operator about their data (an e-mail address, for example). */
  readonly contact: OperatorText;
  /** How long backups of the server's data volume are kept, in words ("30 days"). */
  readonly backupRetention: OperatorText;
  /** What the proxy in front of the server (Nginx Proxy Manager) logs, and for how long. */
  readonly proxyLogs: OperatorText;
} = {
  name: { en: '[operator name]', nl: '[naam van de verantwoordelijke]' },
  contact: { en: '[contact address]', nl: '[contactadres]' },
  backupRetention: { en: '[how long backups are kept]', nl: '[hoe lang back-ups bewaard blijven]' },
  proxyLogs: {
    en: '[what the proxy in front of the server logs, and for how long]',
    nl: '[wat de proxy voor de server logt, en hoe lang]',
  },
};

/** An operator's text in the active language. */
export function operatorText(value: OperatorText): string {
  return typeof value === 'string' ? value : value[getLocale()];
}
