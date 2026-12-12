/** Shown instead of a screen that needs the server while no device token is saved. */
import { href } from '../routes.ts';

export function TokenPrompt(props: { readonly title: string }) {
  return (
    <section className="screen token-prompt" aria-labelledby="token-prompt-title">
      <h2 id="token-prompt-title">{props.title}</h2>
      <p>
        Sprinter plans your journeys on your own Sprinter server, which answers only phones that
        send your device token. Enter it once in Settings; it is stored on this phone only.
      </p>
      <a className="button primary" href={href({ name: 'settings' })}>
        Enter device token
      </a>
    </section>
  );
}
