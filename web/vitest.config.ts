import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // The app's tests run in a simulated browser (jsdom, React): app/vitest.config.ts.
    projects: ['app/vitest.config.ts'],
    coverage: {
      provider: 'v8',
      include: ['app/src/**/*.{ts,tsx}'],
      // The app's entry points are exercised by Playwright (make e2e).
      exclude: [
        '**/*.test.ts',
        '**/*.test.tsx',
        'app/src/main.tsx',
        'app/src/pwa.ts',
        'app/src/test/**',
      ],
    },
  },
});
