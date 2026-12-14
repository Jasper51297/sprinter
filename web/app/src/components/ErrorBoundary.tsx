/**
 * The app's last line of defence: when a screen throws while drawing (an answer of a shape no
 * check foresaw), the app shows a plain message with "Reload" instead of a blank page. Nothing
 * about the error is shown or logged: its message could hold server content.
 */
import { Component, type ReactNode } from 'react';
import { t } from '../i18n/index.ts';

interface State {
  readonly failed: boolean;
}

export class ErrorBoundary extends Component<{ readonly children: ReactNode }, State> {
  override state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  override render(): ReactNode {
    if (!this.state.failed) {
      return this.props.children;
    }
    return (
      <div className="shell">
        <main className="main">
          <p role="alert">{t('app.crashed')}</p>
          <button type="button" className="button primary" onClick={() => window.location.reload()}>
            {t('app.reload')}
          </button>
        </main>
      </div>
    );
  }
}
