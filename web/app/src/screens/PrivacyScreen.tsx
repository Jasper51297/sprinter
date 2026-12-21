/**
 * The privacy notice, in the active language: who runs the server (the server's `operator` texts,
 * placeholders while it sends none: `operator.ts`), what the server stores per account and what
 * it does not, how long it keeps it (the numbers come from the server's `GET /api/auth/state`), what an admin can do (including
 * recovering any account with a recovery link), export and deletion, and the safety note. Shown
 * at `#/privacy` signed in or not, and inside the sign-up and claim forms.
 */
import type { AuthState } from '@sprinter/contracts';
import { t } from '../i18n/index.ts';
import { operatorText } from '../operator.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

export type Retention = Pick<
  AuthState,
  'inactiveDays' | 'sessionIdleDays' | 'sessionMaxDays' | 'auditDays' | 'operator'
>;

function days(n: number | undefined, fallback: string): string {
  return n === undefined ? fallback : t('privacy.days', { count: n });
}

export function PrivacyNotice(props: { readonly retention: Retention | null }) {
  const r = props.retention;
  return (
    <div className="privacy">
      <h3>{t('privacy.who.title')}</h3>
      <p>
        {t('privacy.who.text', {
          name: operatorText(r?.operator, 'name'),
          contact: operatorText(r?.operator, 'contact'),
        })}
      </p>

      <h3>{t('privacy.stored.title')}</h3>
      <ul>
        <li>{t('privacy.stored.account')}</li>
        <li>{t('privacy.stored.passkeys')}</li>
        <li>{t('privacy.stored.sessions')}</li>
        <li>{t('privacy.stored.codes')}</li>
        <li>{t('privacy.stored.profiles')}</li>
        <li>{t('privacy.stored.favourites')}</li>
        <li>{t('privacy.stored.outcomes')}</li>
        <li>{t('privacy.stored.audit')}</li>
      </ul>
      <p>{t('privacy.stored.learning')}</p>

      <h3>{t('privacy.notStored.title')}</h3>
      <ul>
        <li>{t('privacy.notStored.journeys')}</li>
        <li>{t('privacy.notStored.personal')}</li>
        <li>
          {t('privacy.notStored.address', { proxyLogs: operatorText(r?.operator, 'proxyLogs') })}
        </li>
        <li>{t('privacy.notStored.location')}</li>
        <li>{t('privacy.notStored.phone')}</li>
      </ul>

      <h3>{t('privacy.howLong.title')}</h3>
      <ul>
        <li>
          {t('privacy.howLong.account', {
            inactive: days(r?.inactiveDays, t('privacy.periodServer')),
          })}
        </li>
        <li>
          {t('privacy.howLong.session', {
            idle: days(r?.sessionIdleDays, t('privacy.someTime')),
            max: days(r?.sessionMaxDays, t('privacy.afterPeriod')),
          })}
        </li>
        <li>
          {t('privacy.howLong.audit', { audit: days(r?.auditDays, t('privacy.periodServer')) })}
        </li>
        <li>
          {t('privacy.howLong.backups', { backups: operatorText(r?.operator, 'backupRetention') })}
        </li>
      </ul>

      <h3>{t('privacy.admin.title')}</h3>
      <p>{t('privacy.admin.text')}</p>

      <h3>{t('privacy.choice.title')}</h3>
      <p>{t('privacy.choice.text')}</p>

      <h3>{t('privacy.safety.title')}</h3>
      <p className="safety">{t('privacy.safety.text')}</p>
    </div>
  );
}

/** `#/privacy` for a signed-in account (the sign-in screens show `PrivacyNotice` themselves). */
export function PrivacyScreen() {
  const app = useApp();
  return (
    <section className="screen privacy-screen" aria-labelledby="privacy-title">
      <h2 id="privacy-title">{t('privacy.title')}</h2>
      <PrivacyNotice retention={app.authState} />
      <a className="button subtle" href={href({ name: 'settings' })}>
        {t('privacy.backToSettings')}
      </a>
    </section>
  );
}
