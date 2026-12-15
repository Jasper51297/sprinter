/**
 * Small icons beside the words for slack and chance. The words carry the meaning (for screen
 * readers too, so the icons are hidden from them); the icon's shape and colour repeat it, so
 * neither colour nor shape alone has to be told apart.
 *
 * - Slack: a meter of four dots, full for 2 min or more, one dot under 30 s.
 * - Chance, by the server's band of it: ✓ for a high chance (90 % or more), ! for medium (70 %
 *   or more), !! for low, ? when it is unknown.
 */
import type { RiskBand, SlackBand } from '../engine/api.ts';

const SLACK: Readonly<Record<SlackBand, { readonly icon: string; readonly tone: string }>> = {
  0: { icon: '●●●●', tone: 'ok' },
  1: { icon: '●●●○', tone: 'ok' },
  2: { icon: '●●○○', tone: 'warn' },
  3: { icon: '●○○○', tone: 'bad' },
  4: { icon: '○○○○', tone: 'bad' },
};

const RISK: Readonly<Record<RiskBand, { readonly icon: string; readonly tone: string }>> = {
  high: { icon: '✓', tone: 'ok' },
  medium: { icon: '!', tone: 'warn' },
  low: { icon: '!!', tone: 'bad' },
  unknown: { icon: '?', tone: 'unknown' },
};

/** The slack band of a transfer from its slack in seconds (the server's bands; 4: below 0 s,
 * a change that does not fit, which only coach advice can show). */
export function slackBandOf(slackS: number): SlackBand {
  if (slackS < 0) {
    return 4;
  }
  if (slackS >= 120) {
    return 0;
  }
  if (slackS >= 60) {
    return 1;
  }
  return slackS >= 30 ? 2 : 3;
}

export function SlackIcon(props: { readonly band: SlackBand }) {
  const { icon, tone } = SLACK[props.band];
  return (
    <span className={`indicator ${tone}`} aria-hidden="true" data-band={props.band}>
      {icon}
    </span>
  );
}

export function RiskIcon(props: { readonly band: RiskBand; readonly known: boolean }) {
  const { icon, tone } = RISK[props.known ? props.band : 'unknown'];
  return (
    <span className={`indicator ${tone}`} aria-hidden="true" data-risk={props.band}>
      {icon}
    </span>
  );
}
