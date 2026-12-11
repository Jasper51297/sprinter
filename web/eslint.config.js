import js from '@eslint/js';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  { ignores: ['node_modules', 'coverage', 'dist', 'contracts/src/generated'] },
  js.configs.recommended,
  ...tseslint.configs.strict,
  {
    // Tests may assert presence with `!` and build fixtures freely.
    files: ['**/*.test.ts'],
    rules: {
      '@typescript-eslint/no-non-null-assertion': 'off',
      '@typescript-eslint/no-dynamic-delete': 'off',
    },
  },
  {
    // The engine is pure: no I/O, no clocks, no randomness that isn't injected.
    files: ['engine/src/**/*.ts'],
    ignores: ['engine/src/**/*.test.ts'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['node:*', 'fs', 'path', 'http', 'https'],
              message: 'engine must stay pure (no I/O)',
            },
          ],
        },
      ],
      'no-restricted-globals': [
        'error',
        { name: 'fetch', message: 'engine must stay pure (no I/O)' },
        { name: 'Date', message: 'engine takes time as an Epoch argument; never reads the clock' },
      ],
      'no-restricted-properties': [
        'error',
        { object: 'Math', property: 'random', message: 'inject a seeded RNG instead' },
      ],
    },
  },
);
