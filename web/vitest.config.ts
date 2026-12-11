import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    projects: [
      {
        test: {
          name: 'node',
          include: ['*/src/**/*.test.ts', '*/test/**/*.test.ts'],
          // The app runs in its own project (jsdom, React): app/vitest.config.ts.
          exclude: ['app/**', '**/node_modules/**'],
        },
      },
      'app/vitest.config.ts',
    ],
    coverage: {
      provider: 'v8',
      include: ['engine/src/**/*.ts', 'verify/src/**/*.ts', 'app/src/**/*.{ts,tsx}'],
      // cli.ts is exercised end to end by `make verify`; the app's entry points by Playwright.
      exclude: [
        '**/*.test.ts',
        '**/*.test.tsx',
        'verify/src/cli.ts',
        'app/src/main.tsx',
        'app/src/pwa.ts',
        'app/src/engine/worker.ts',
        'app/src/engine/client.ts',
        'app/src/test/**',
      ],
      thresholds: {
        // Definition of done #4: no untested branch in the transfer-time calculation.
        'engine/src/transfer/**': { branches: 100, functions: 100, lines: 100, statements: 100 },
        'engine/src/**': { branches: 90, functions: 90, lines: 90, statements: 90 },
      },
    },
  },
});
