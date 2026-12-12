import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: [
      'node_modules',
      'coverage',
      'dist',
      'contracts/src/generated',
      'app/dist',
      'app/dev-dist',
      'app/playwright-report',
      'app/test-results',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.strict,
  {
    // Tests may assert presence with `!` and build fixtures freely.
    files: ['**/*.test.ts', '**/*.test.tsx'],
    rules: {
      '@typescript-eslint/no-non-null-assertion': 'off',
      '@typescript-eslint/no-dynamic-delete': 'off',
    },
  },
  {
    // The PWA: React hooks rules, and no way to render raw HTML (React escapes everything else).
    files: ['app/src/**/*.ts', 'app/src/**/*.tsx'],
    ...reactHooks.configs.flat.recommended,
    rules: {
      ...reactHooks.configs.flat.recommended.rules,
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: 'never render raw HTML: React escapes data only when it renders text',
        },
        {
          selector: "MemberExpression[property.name='innerHTML']",
          message: 'never write raw HTML into the DOM',
        },
      ],
      'no-restricted-properties': [
        'error',
        {
          object: 'navigator',
          property: 'geolocation',
          message: 'Sprinter does not use location',
        },
      ],
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@sprinter/engine', '@sprinter/engine/*'],
              message: 'the app is a thin client: routing runs on the server (decision D15)',
            },
          ],
        },
      ],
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
