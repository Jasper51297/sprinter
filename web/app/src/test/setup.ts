// Vitest setup for the app project (jsdom): jest-dom matchers, an in-memory IndexedDB, cleanup,
// the device's language (English in jsdom) again after each test, and Testing Library's wait.
import '@testing-library/jest-dom/vitest';
import 'fake-indexeddb/auto';
import { cleanup, configure } from '@testing-library/react';
import { afterEach } from 'vitest';
import { resetLanguage } from '../i18n/index.ts';

// findBy and waitFor wait up to 3 s: the whole suite runs in parallel, and on a busy machine
// 1 s (the default) is too short for a screen that is merely slow, not wrong.
configure({ asyncUtilTimeout: 3000 });

afterEach(() => {
  // Some pure-logic files run in the plain node environment (no DOM).
  if (typeof window !== 'undefined') {
    cleanup();
    window.location.hash = '';
  }
  resetLanguage();
});
