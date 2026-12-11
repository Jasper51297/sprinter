import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    include: ['*/src/**/*.test.ts', '*/test/**/*.test.ts'],
    coverage: {
      provider: 'v8',
      include: ['engine/src/**/*.ts', 'verify/src/**/*.ts'],
      // cli.ts is exercised end to end by `make verify`.
      exclude: ['**/*.test.ts', 'verify/src/cli.ts'],
      thresholds: {
        // Definition of done #4: no untested branch in the transfer-time calculation.
        'engine/src/transfer/**': { branches: 100, functions: 100, lines: 100, statements: 100 },
        'engine/src/**': { branches: 90, functions: 90, lines: 90, statements: 90 },
      },
    },
  },
});
