/**
 * Who runs this Sprinter server, for the privacy notice (`screens/PrivacyScreen.tsx`).
 *
 * The server sends the operator's texts with its auth state (`operator` in
 * `GET /api/auth/state`), each in English and Dutch, from its settings
 * (`SPRINTER_OPERATOR_NAME`, `SPRINTER_OPERATOR_CONTACT`, `SPRINTER_BACKUP_RETENTION`,
 * `SPRINTER_PROXY_LOGS`, each with an optional `_NL` variant). A text the server does not send
 * (not set, or the server unreachable) shows as its placeholder in square brackets, so an
 * unfinished notice is easy to see. The notice renders every text as plain text.
 */
import type { OperatorText, OperatorTexts } from '@sprinter/contracts';
import { getLocale } from './i18n/index.ts';

export type OperatorField = keyof OperatorTexts;

const PLACEHOLDERS: Readonly<Record<OperatorField, OperatorText>> = {
  name: { en: '[operator name]', nl: '[naam van de verantwoordelijke]' },
  contact: { en: '[contact address]', nl: '[contactadres]' },
  backupRetention: { en: '[how long backups are kept]', nl: '[hoe lang back-ups bewaard blijven]' },
  proxyLogs: {
    en: '[what the proxy in front of the server logs, and for how long]',
    nl: '[wat de proxy voor de server logt, en hoe lang]',
  },
};

/** The operator's text for `field` in the active language, or its placeholder. */
export function operatorText(
  texts: OperatorTexts | null | undefined,
  field: OperatorField,
): string {
  return (texts?.[field] ?? PLACEHOLDERS[field])[getLocale()];
}
