/**
 * The privacy notice: who runs the server (`operator.ts`, placeholders until the operator fills
 * them in), what the server stores per account and what it does not, how long it keeps it
 * (the numbers come from the server's `GET /api/auth/state`), what an admin can do (including
 * recovering any account with a recovery link), export and deletion, and the safety note. Shown
 * at `#/privacy` signed in or not, and inside the sign-up and claim forms.
 */
import type { AuthState } from '@sprinter/contracts';
import { OPERATOR } from '../operator.ts';
import { href } from '../routes.ts';
import { useApp } from '../state.tsx';

export type Retention = Pick<AuthState, 'inactiveDays' | 'sessionIdleDays' | 'sessionMaxDays'>;

function days(n: number | undefined, fallback: string): string {
  return n === undefined ? fallback : `${n} days`;
}

export function PrivacyNotice(props: { readonly retention: Retention | null }) {
  const r = props.retention;
  const inactive = days(r?.inactiveDays, 'the period this server sets');
  return (
    <div className="privacy">
      <h3>Who is responsible</h3>
      <p>
        This Sprinter server is run by {OPERATOR.name}. For questions about your data, contact{' '}
        {OPERATOR.contact}. Sprinter is not made or run by NS or any other transport operator.
      </p>

      <h3>What is stored with your account</h3>
      <ul>
        <li>
          Your username, a random account id, your role, when you created the account and accepted
          this notice, and the last day you used Sprinter (the day only, not the time).
        </li>
        <li>
          Your passkeys: their public key, the name you gave them, when they were added and last
          used, and whether they are synced. The private key never leaves your device.
        </li>
        <li>
          Your sessions: a hash of each session&apos;s secret, when it started, was last used and
          ends. The secret itself is a cookie in your browser that the app cannot read.
        </li>
        <li>Your recovery codes, as hashes only.</li>
        <li>Your four mobility profiles, the one you search with, and your learning setting.</li>
        <li>
          The outcomes you log: which change you made, at which station and platforms, between which
          trains, on which day and time, how it went, the seconds you give, and what Sprinter
          predicted.
        </li>
        <li>
          Audit entries about your account (when, which account did what to it, such as an admin
          disabling it), with random ids, never journeys.
        </li>
      </ul>
      <p>
        What Sprinter learns from your outcomes (your pace, corrections per platform pair) is worked
        out in the server&apos;s memory and only used for your own searches.
      </p>

      <h3>What is not stored</h3>
      <ul>
        <li>
          The journeys you search for: the server plans them and forgets them once it has answered.
          They are never logged.
        </li>
        <li>No e-mail address, real name, phone number or location. No analytics or trackers.</li>
        <li>
          Your network address is used, in memory only, to limit sign-ups and failed attempts (for
          at most an hour). Sprinter&apos;s own logs never hold addresses, usernames or journeys.
          The proxy in front of the server: {OPERATOR.proxyLogs}.
        </li>
        <li>
          On this phone, Sprinter keeps your latest search result so it survives a restart. Signing
          out removes it.
        </li>
      </ul>

      <h3>How long</h3>
      <ul>
        <li>
          Your account and everything above: until you delete it, an admin deletes it, or it has not
          been used for {inactive}.
        </li>
        <li>
          A session ends {days(r?.sessionIdleDays, 'some time')} after its last use and at the
          latest {days(r?.sessionMaxDays, 'after the period this server sets')} after it began.
        </li>
        <li>
          Audit entries are deleted after the period set on the server (365 days unless the operator
          changed it).
        </li>
        <li>
          Deleted data is removed from the database at once; backups of the server keep it until
          they are deleted: {OPERATOR.backupRetention}.
        </li>
      </ul>

      <h3>What an admin can do</h3>
      <p>
        An admin of this server sees account details only (username, when it was created and last
        used, and how many outcomes, passkeys and sessions it has), never your journeys or outcomes.
        An admin can disable or delete an account, and can create a recovery link for any account:
        whoever opens that link can add a passkey to the account and sign in to it. Each use of a
        recovery link, and every admin action on your account, is listed under &quot;Recent security
        events&quot; on your Account screen.
      </p>

      <h3>Your data, your choice</h3>
      <p>
        On the Account screen you can download everything the server holds about you (export) and
        delete your account with all its data at once. You can edit your profiles and delete
        outcomes yourself. You may also complain to the Dutch data protection authority (Autoriteit
        Persoonsgegevens).
      </p>

      <h3>Safety</h3>
      <p className="safety">
        Running between platforms is at your own risk. Mind other people, stairs and the platform
        edge, and never force a closing door. Sprinter&apos;s bets, chances and walking times are
        Sprinter&apos;s own estimates, not NS information, and no operator guarantees these
        connections.
      </p>
    </div>
  );
}

/** `#/privacy` for a signed-in account (the sign-in screens show `PrivacyNotice` themselves). */
export function PrivacyScreen() {
  const app = useApp();
  return (
    <section className="screen privacy-screen" aria-labelledby="privacy-title">
      <h2 id="privacy-title">Privacy notice</h2>
      <PrivacyNotice retention={app.authState} />
      <a className="button subtle" href={href({ name: 'settings' })}>
        Back to Settings
      </a>
    </section>
  );
}
