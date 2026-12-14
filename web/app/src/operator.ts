/**
 * Who runs this Sprinter server, for the privacy notice (`screens/PrivacyScreen.tsx`).
 *
 * The operator fills these in before deploying, then rebuilds the app. Until then the notice
 * shows the placeholders in square brackets, so an unfinished notice is easy to see. Nothing
 * here is secret: it is shown to everyone who opens the app.
 */
export const OPERATOR = {
  /** The person or organisation responsible for this server and its data. */
  name: '[operator name]',
  /** How people reach the operator about their data (an e-mail address, for example). */
  contact: '[contact address]',
  /** How long backups of the server's data volume are kept, in words ("30 days"). */
  backupRetention: '[how long backups are kept]',
  /** What the proxy in front of the server (Nginx Proxy Manager) logs, and for how long. */
  proxyLogs: '[what the proxy in front of the server logs, and for how long]',
} as const;
