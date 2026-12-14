// Vitest setup for the app project (jsdom): jest-dom matchers, an in-memory IndexedDB, cleanup,
// and the device's language (English in jsdom) again after each test.
import '@testing-library/jest-dom/vitest';
import 'fake-indexeddb/auto';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';
import { resetLanguage } from '../i18n/index.ts';

afterEach(() => {
  // Some pure-logic files run in the plain node environment (no DOM).
  if (typeof window !== 'undefined') {
    cleanup();
    window.location.hash = '';
  }
  resetLanguage();
});
